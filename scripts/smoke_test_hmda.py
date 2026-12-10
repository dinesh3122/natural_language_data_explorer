"""Run deterministic end-to-end regression cases against the real HMDA DB.

This smoke suite deliberately uses a static provider fixture. It exercises the
production schema catalog, preflight layer, SQLGlot guardrails, read-only
executor, and answer formatter without requiring a hosted model or Ollama.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

# Keep the script runnable directly from the repository root.
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from hmda_explorer.config import DATA_DIR
from hmda_explorer.providers.contract import (
    LLMProvider,
    ProviderHealth,
    ProviderRequest,
    ProviderResult,
)
from hmda_explorer.query.executor import ReadOnlyExecutor
from hmda_explorer.query.guardrails import GuardrailError
from hmda_explorer.query.query_plan import QueryPlan
from hmda_explorer.query.schema_retrieval import RetrievalResult
from hmda_explorer.query.service import QueryService
from hmda_explorer.schema import load_schema


DEFAULT_DATABASE = DATA_DIR / "hmda_2024.sqlite3"


class StaticProvider(LLMProvider):
    """Return frozen plans so the smoke test is independent of model output."""

    provider_name = "smoke-test"
    model_name = "static-plan-fixture"

    def __init__(self, plans: Mapping[str, QueryPlan]):
        self.plans = dict(plans)
        self.requests: list[ProviderRequest] = []

    def generate(self, provider_request: ProviderRequest) -> ProviderResult:
        self.requests.append(provider_request)
        try:
            plan = self.plans[provider_request.question]
        except KeyError as exc:
            raise AssertionError(
                f"No smoke plan registered for question: {provider_request.question}"
            ) from exc
        return ProviderResult(
            request_id=provider_request.request_id,
            provider=self.provider_name,
            model=self.model_name,
            plan=plan,
            expected_request_id=provider_request.request_id,
        )

    def health(self) -> ProviderHealth:
        return ProviderHealth(
            provider=self.provider_name,
            model=self.model_name,
            available=True,
            message="static smoke provider ready",
        )


class FullSchemaRetriever:
    """Keep this smoke run offline while using the complete catalog contract."""

    def __init__(self, catalog: Any):
        self.catalog = catalog

    def retrieve(self, question: str) -> RetrievalResult:
        del question
        fields = tuple(self.catalog.prompt_schema())
        return RetrievalResult(
            decision="proceed",
            schema=fields,
            selected_fields=tuple(field["name"] for field in fields),
            schema_chars=len(json.dumps(fields, separators=(",", ":")),),
        )


@dataclass(frozen=True)
class SmokeCase:
    name: str
    question: str
    plan: QueryPlan | None
    check: Callable[[Any], None] | None = None


def _query_plan(sql: str, parameters: Mapping[str, Any] | None = None) -> QueryPlan:
    return QueryPlan(
        kind="query",
        sql=sql,
        parameters=dict(parameters or {}),
    )


def _cases() -> tuple[SmokeCase, ...]:
    return (
        SmokeCase(
            name="county aggregation",
            question="How many applications were there by county?",
            plan=_query_plan(
                """
                SELECT county_name, COUNT(*) AS application_count
                FROM v_hmda_applications
                GROUP BY county_name
                ORDER BY application_count DESC
                LIMIT 10
                """
            ),
            check=lambda response: _assert_equal(
                response.rows,
                (
                    ("Los Angeles County", 199965),
                    ("Santa Barbara County", 8916),
                ),
            ),
        ),
        SmokeCase(
            name="numeric aggregate by county",
            question="What is the average loan amount by county?",
            plan=_query_plan(
                """
                SELECT county_name,
                       AVG(loan_amount_numeric) AS average_loan_amount,
                       COUNT(loan_amount_numeric) AS applications_with_loan_amount
                FROM v_hmda_applications
                WHERE loan_amount_numeric IS NOT NULL
                GROUP BY county_name
                ORDER BY county_name
                LIMIT 10
                """
            ),
            check=_assert_average_loan_amounts,
        ),
        SmokeCase(
            name="categorical label filter",
            question="How many Los Angeles applications were conventional loans?",
            plan=_query_plan(
                """
                SELECT COUNT(*) AS application_count
                FROM v_hmda_applications
                WHERE county_name = :county
                  AND loan_type_label = :loan_type
                LIMIT 10
                """,
                {
                    "county": "Los Angeles County",
                    "loan_type": (
                        "Conventional (not insured or guaranteed by FHA, VA, RHS, or FSA)"
                    ),
                },
            ),
            check=lambda response: _assert_equal(response.rows, ((173772,),)),
        ),
        SmokeCase(
            name="derived semantic field",
            question="What percentage of applicants were Hispanic?",
            plan=_query_plan(
                """
                SELECT COUNT(*) AS hispanic_applications,
                       100.0 * COUNT(*) /
                         NULLIF((SELECT COUNT(*) FROM v_hmda_applications), 0)
                         AS hispanic_percentage
                FROM v_hmda_applications
                WHERE derived_ethnicity = :ethnicity
                LIMIT 10
                """,
                {"ethnicity": "Hispanic or Latino"},
            ),
            check=lambda response: _assert_hispanic_result(response),
        ),
        SmokeCase(
            name="mixed-type exempt status",
            question="How many applications had an exempt combined loan-to-value ratio?",
            plan=_query_plan(
                """
                SELECT COUNT(*) AS exempt_applications
                FROM v_hmda_applications
                WHERE combined_loan_to_value_ratio_status = :status
                LIMIT 10
                """,
                {"status": "exempt"},
            ),
            check=lambda response: _assert_equal(response.rows, ((1128,),)),
        ),
        SmokeCase(
            name="range status",
            question="How many applications report an applicant age range?",
            plan=_query_plan(
                """
                SELECT COUNT(*) AS range_applications
                FROM v_hmda_applications
                WHERE ageapplicant_status = :status
                LIMIT 10
                """,
                {"status": "range"},
            ),
            check=lambda response: _assert_equal(response.rows, ((186217,),)),
        ),
        SmokeCase(
            name="ambiguous preflight",
            question="How many exemptions were there in August?",
            plan=None,
            check=lambda response: _assert_equal(response.kind, "clarification"),
        ),
    )


def _assert_equal(actual: Any, expected: Any) -> None:
    if actual != expected:
        raise AssertionError(f"expected {expected!r}, got {actual!r}")


def _assert_average_loan_amounts(response: Any) -> None:
    expected = (
        ("Los Angeles County", 603374.2654964619, 199965),
        ("Santa Barbara County", 594796.9941677883, 8916),
    )
    if len(response.rows) != len(expected):
        raise AssertionError(f"expected {len(expected)} rows, got {len(response.rows)}")
    for actual, target in zip(response.rows, expected):
        if actual[0] != target[0] or actual[2] != target[2]:
            raise AssertionError(f"unexpected average row: {actual!r}")
        if abs(actual[1] - target[1]) > 1e-6:
            raise AssertionError(f"unexpected average value: {actual!r}")


def _assert_hispanic_result(response: Any) -> None:
    actual_count, actual_percentage = response.rows[0]
    if actual_count != 48398 or abs(actual_percentage - 23.1701303613062) > 1e-9:
        raise AssertionError(f"unexpected Hispanic result: {response.rows!r}")


def run_smoke(database_path: Path) -> dict[str, Any]:
    if not database_path.exists():
        raise FileNotFoundError(
            f"Database is missing: {database_path}. Run scripts/bootstrap_hmda_db.py first."
        )

    catalog = load_schema()
    cases = _cases()
    provider = StaticProvider(
        {case.question: case.plan for case in cases if case.plan is not None}
    )
    service = QueryService(
        provider=provider,
        catalog=catalog,
        executor=ReadOnlyExecutor(database_path, timeout_seconds=10),
        schema_retriever=FullSchemaRetriever(catalog),
    )
    results: list[dict[str, Any]] = []

    for index, case in enumerate(cases, start=1):
        if case.plan is None:
            response = service.run(case.question, request_id=f"smoke-{index}")
        else:
            response = service.run(case.question, request_id=f"smoke-{index}")
        if case.check is not None:
            case.check(response)
        results.append(
            {
                "name": case.name,
                "kind": response.kind,
                "returned_row_count": response.returned_row_count,
            }
        )

    rejected_sql = "SELECT co FROM v_hmda_applications LIMIT 1"
    try:
        service.provider.plans["Use an unknown field"] = _query_plan(rejected_sql)
        service.run("Use an unknown field", request_id="smoke-invalid")
    except GuardrailError as error:
        if error.code != "unknown_column" or error.sql != rejected_sql:
            raise AssertionError("invalid-column diagnostics were not preserved") from error
        results.append(
            {
                "name": "unknown column diagnostics",
                "kind": "rejected",
                "code": error.code,
                "sql_included": True,
            }
        )
    else:
        raise AssertionError("unknown-column smoke case was not rejected")

    if len(provider.requests) != len([case for case in cases if case.plan is not None]) + 1:
        raise AssertionError("preflight did not stop the ambiguous question")

    return {
        "status": "passed",
        "database": str(database_path),
        "case_count": len(results),
        "provider_call_count": len(provider.requests),
        "cases": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    args = parser.parse_args()
    try:
        print(json.dumps(run_smoke(args.database), indent=2))
    except (AssertionError, FileNotFoundError, OSError, ValueError) as error:
        print(json.dumps({"status": "failed", "error": str(error)}))
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
