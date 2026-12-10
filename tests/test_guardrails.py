import pytest

from hmda_explorer.providers.contract import QueryPlan, QueryPlanValidationError
from hmda_explorer.query.guardrails import (
    GuardrailError,
    GuardrailPolicy,
    validate_query_plan,
)
from hmda_explorer.schema import load_schema


@pytest.fixture
def policy() -> GuardrailPolicy:
    return GuardrailPolicy.from_catalog(load_schema())


def validate(sql: str, policy: GuardrailPolicy, parameters=None):
    return validate_query_plan(
        QueryPlan(kind="query", sql=sql, parameters=parameters or {}),
        policy,
    )


def test_guardrails_enable_joins_ctes_subqueries_and_windows(policy):
    join = validate(
        """
        SELECT a.county_name, b.county_name
        FROM v_hmda_applications AS a
        JOIN v_hmda_applications AS b ON a.row_id = b.row_id
        LIMIT 2
        """,
        policy,
    )
    cte = validate(
        """
        WITH county_counts AS (
            SELECT county_name, COUNT(*) AS application_count
            FROM v_hmda_applications
            GROUP BY county_name
        )
        SELECT * FROM county_counts LIMIT 10
        """,
        policy,
    )
    subquery = validate(
        """
        SELECT county_name
        FROM v_hmda_applications
        WHERE row_id IN (
            SELECT row_id FROM v_hmda_applications LIMIT 2
        )
        LIMIT 10
        """,
        policy,
    )
    window = validate(
        """
        SELECT county_name,
               ROW_NUMBER() OVER (
                   PARTITION BY county_name ORDER BY loan_amount_numeric DESC
               ) AS ranking
        FROM v_hmda_applications
        LIMIT 10
        """,
        policy,
    )

    assert join.features["joins"] == 1
    assert cte.features["ctes"] == 1
    assert subquery.features["subqueries"] == 1
    assert window.features["window_functions"] == 1


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("DELETE FROM v_hmda_applications", "statement_not_allowed"),
        ("SELECT * FROM unknown_table LIMIT 1", "unknown_table"),
        ("SELECT unknown_column FROM v_hmda_applications LIMIT 1", "unknown_column"),
        (
            "SELECT unknown_column AS unknown_column FROM v_hmda_applications LIMIT 1",
            "unknown_column",
        ),
        (
            "SELECT * FROM v_hmda_applications WHERE county_code = '06037' LIMIT 1",
            "literal_must_be_parameterized",
        ),
        ("SELECT * FROM v_hmda_applications", "unbounded_result"),
        (
            "SELECT * FROM v_hmda_applications -- bypass\nLIMIT 1",
            "comments_not_allowed",
        ),
        (
            "SELECT LOAD_EXTENSION(:name) FROM v_hmda_applications LIMIT 1",
            "unsafe_function",
        ),
        ("SELECT * FROM v_hmda_applications LIMIT 101", "result_limit_exceeded"),
    ],
)
def test_guardrails_reject_unsafe_or_unbounded_sql(policy, sql, code):
    with pytest.raises(QueryPlanValidationError) as error:
        parameters = {"name": "x"} if ":name" in sql else {}
        validate(sql, policy, parameters)
    assert isinstance(error.value, GuardrailError)
    assert error.value.code == code


def test_guardrails_require_matching_named_parameters(policy):
    with pytest.raises(GuardrailError, match="Missing SQL parameters"):
        validate(
            "SELECT * FROM v_hmda_applications WHERE county_code = :county LIMIT 1",
            policy,
        )
    with pytest.raises(GuardrailError, match="Unused SQL parameters"):
        validate(
            "SELECT * FROM v_hmda_applications LIMIT 1",
            policy,
            {"county": "06037"},
        )


def test_guardrails_allow_scalar_aggregate_without_limit(policy):
    validated = validate(
        "SELECT COUNT(*) AS application_count FROM v_hmda_applications",
        policy,
    )
    assert validated.features == {
        "joins": 0,
        "ctes": 0,
        "subqueries": 0,
        "window_functions": 0,
    }


def test_guardrails_allow_output_alias_in_ordering(policy):
    validated = validate(
        "SELECT county_name, COUNT(*) AS application_count "
        "FROM v_hmda_applications GROUP BY county_name "
        "ORDER BY application_count DESC LIMIT 10",
        policy,
    )
    assert validated.features["window_functions"] == 0

