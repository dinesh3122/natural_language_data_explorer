import sqlite3

import pytest

from hmda_explorer.providers.contract import (
    LLMProvider,
    ProviderHealth,
    ProviderRequest,
    ProviderResult,
    QueryPlan,
    QueryPlanValidationError,
)
from hmda_explorer.query.executor import ReadOnlyExecutor
from hmda_explorer.query.guardrails import GuardrailPolicy
from hmda_explorer.query.service import (
    QueryService,
    QueryServiceInputError,
)
from hmda_explorer.schema import load_schema


class StubProvider(LLMProvider):
    provider_name = "stub"
    model_name = "test-model"

    def __init__(self, plan):
        self.plan = plan
        self.requests: list[ProviderRequest] = []

    def generate(self, provider_request):
        self.requests.append(provider_request)
        return ProviderResult(
            request_id=provider_request.request_id,
            provider=self.provider_name,
            model=self.model_name,
            plan=self.plan,
        )

    def health(self):
        return ProviderHealth(
            provider=self.provider_name,
            model=self.model_name,
            available=True,
            message="stub ready",
        )


class FakeCatalog:
    manifest = {
        "manifest_version": "test",
        "scope": {
            "activity_year": 2024,
            "counties": [
                {"fips": "06037", "name": "Los Angeles County"},
                {"fips": "06083", "name": "Santa Barbara County"},
            ],
        },
        "companion_scope": {
            "range_fields": {},
            "value_status_fields": [],
        },
    }
    queryable_columns = ("row_id", "county_name", "amount")

    def prompt_schema(self):
        return [
            {"name": name, "description": name, "semantic_type": "test"}
            for name in self.queryable_columns
        ]

    def validate_database_schema(self, connection):
        names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            )
        }
        if "v_hmda_applications" not in names:
            raise ValueError("fixture is missing the application view")


def database(tmp_path):
    path = tmp_path / "fixture.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE v_hmda_applications "
            "(row_id INTEGER, county_name TEXT, amount REAL)"
        )
        connection.executemany(
            "INSERT INTO v_hmda_applications VALUES (?, ?, ?)",
            [(1, "Los Angeles County", 100.0), (2, "Santa Barbara County", 200.0)],
        )
    return path


def make_service(tmp_path, plan):
    provider = StubProvider(plan)
    service = QueryService(
        provider=provider,
        catalog=FakeCatalog(),
        executor=ReadOnlyExecutor(database(tmp_path)),
        guardrail_policy=GuardrailPolicy(
            allowed_columns=frozenset(FakeCatalog.queryable_columns)
        ),
    )
    return service, provider


def test_query_service_executes_plan_and_formats_result(tmp_path):
    service, provider = make_service(
        tmp_path,
        QueryPlan(
            kind="query",
            sql=(
                "SELECT county_name, SUM(amount) AS total "
                "FROM v_hmda_applications GROUP BY county_name LIMIT 10"
            ),
        ),
    )

    response = service.run("What is the total amount by county?", request_id="req-1")

    assert response.kind == "query"
    assert response.request_id == "req-1"
    assert response.columns == ("county_name", "total")
    assert response.returned_row_count == 2
    assert response.sql is not None
    assert response.answer.startswith("The query returned 2 rows.")
    assert provider.requests[0].request_id == "req-1"


def test_query_service_returns_bound_parameters(tmp_path):
    service, _ = make_service(
        tmp_path,
        QueryPlan(
            kind="query",
            sql=(
                "SELECT county_name FROM v_hmda_applications "
                "WHERE county_name = :county LIMIT 10"
            ),
            parameters={"county": "Los Angeles County"},
        ),
    )

    response = service.run("Show Los Angeles applications")

    assert response.parameters == {"county": "Los Angeles County"}
    assert response.rows == (("Los Angeles County",),)


def test_query_service_preflight_returns_clarification_without_calling_provider(
    tmp_path,
):
    service, provider = make_service(
        tmp_path,
        QueryPlan(kind="query", sql="SELECT 1"),
    )

    response = service.run("How many exemptions were there in August?")

    assert response.kind == "clarification"
    assert response.sql is None
    assert response.parameters == {}
    assert "application month" in response.clarification
    assert provider.requests == []


@pytest.mark.parametrize("kind", ["clarification", "refusal"])
def test_query_service_returns_non_executable_plan_without_execution(tmp_path, kind):
    plan = (
        QueryPlan(kind="clarification", clarification="Which county do you mean?")
        if kind == "clarification"
        else QueryPlan(kind="refusal", refusal_reason="The dataset cannot answer that.")
    )
    service, _ = make_service(tmp_path, plan)

    response = service.run("Please answer this", request_id="req-2")

    assert response.kind == kind
    assert response.sql is None
    assert response.columns == ()
    assert response.returned_row_count is None
    assert response.answer


def test_query_service_rejects_blank_questions(tmp_path):
    service, _ = make_service(
        tmp_path,
        QueryPlan(kind="clarification", clarification="not reached"),
    )

    with pytest.raises(QueryServiceInputError):
        service.run("   ")


def test_query_service_propagates_query_plan_validation_errors(tmp_path):
    service, _ = make_service(
        tmp_path,
        QueryPlan(
            kind="query",
            sql="SELECT unknown_column FROM v_hmda_applications LIMIT 1",
        ),
    )

    with pytest.raises(QueryPlanValidationError):
        service.run("Use an unknown field")


def test_query_service_readiness_reports_database_schema_and_provider(tmp_path):
    service, _ = make_service(
        tmp_path,
        QueryPlan(kind="clarification", clarification="not reached"),
    )

    report = service.readiness()

    assert report.status == "ready"
    assert report.checks["database"]["available"] is True
    assert report.checks["schema"]["available"] is True
    assert report.checks["provider"]["available"] is True
