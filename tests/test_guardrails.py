import pytest

from hmda_explorer.providers.contract import QueryPlanValidationError
from hmda_explorer.query.query_plan import QueryPlan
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
        ("SELECT * FROM v_hmda_applications", "unbounded_result"),
        (
            "SELECT * FROM v_hmda_applications -- bypass\nLIMIT 1",
            "comments_not_allowed",
        ),
        ("SELECT LOAD_EXTENSION(:name) FROM v_hmda_applications LIMIT 1", "unsafe_function"),
        ("SELECT * FROM v_hmda_applications LIMIT 101", "result_limit_exceeded"),
        (
            "SELECT * FROM v_hmda_applications LIMIT 10 OFFSET 10001",
            "offset_exceeded",
        ),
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


def test_guardrails_allow_numeric_constants_and_sql_constants(policy):
    validated = validate(
        "SELECT COUNT(*) AS total_applications, "
        "COUNT(CASE WHEN derived_ethnicity = :ethnicity THEN 1 END) "
        "AS hispanic_applications, "
        "100.0 * COUNT(CASE WHEN derived_ethnicity = :ethnicity THEN 1 END) "
        "/ NULLIF(COUNT(*), 0) AS hispanic_percentage "
        "FROM v_hmda_applications",
        policy,
        {"ethnicity": "Hispanic or Latino"},
    )
    assert validated.sql.startswith("SELECT COUNT(*)")

    validate(
        "SELECT NULL, TRUE, FALSE, 2024 FROM v_hmda_applications LIMIT 1",
        policy,
    )


def test_guardrails_reject_raw_coded_columns_in_favor_of_label_companions(policy):
    with pytest.raises(GuardrailError) as error:
        validate(
            'SELECT COUNT(*) FROM v_hmda_applications '
            'WHERE "applicant_ethnicity-1" = :ethnicity',
            policy,
            {"ethnicity": "Hispanic or Latino"},
        )

    assert error.value.code == "coded_column_not_queryable"
    assert "applicant_ethnicity-1_label" in str(error.value)


def test_guardrails_do_not_reject_safe_categorical_values_by_dictionary_domain(policy):
    validate(
        'SELECT COUNT(*) FROM v_hmda_applications '
        'WHERE "applicant_ethnicity-1_label" = :ethnicity',
        policy,
        {"ethnicity": "Hispanic or Latino"},
    )
    # Semantic label correctness is measured through the eval suite rather than
    # treated as a hard SQL-safety boundary.
    validate(
        "SELECT COUNT(*) FROM v_hmda_applications "
        "WHERE derived_ethnicity = :ethnicity",
        policy,
        {"ethnicity": "Hispanic"},
    )


@pytest.mark.parametrize(
    ("sql", "parameters"),
    [
        (
            "SELECT COUNT(*) FROM v_hmda_applications "
            "WHERE activity_year = :year",
            {"year": 2024},
        ),
        (
            "SELECT COUNT(*) FROM v_hmda_applications "
            "WHERE county_name IN (:la, :santa_barbara)",
            {
                "la": "Los Angeles County",
                "santa_barbara": "Santa Barbara County",
            },
        ),
        (
            "SELECT COUNT(*) FROM v_hmda_applications "
            "WHERE county_code IN (:la, :santa_barbara)",
            {"la": "06037", "santa_barbara": "06083"},
        ),
    ],
)
def test_guardrails_allow_only_in_scope_year_and_counties(
    policy, sql, parameters
):
    validate(sql, policy, parameters)


@pytest.mark.parametrize(
    ("sql", "parameters", "code"),
    [
        (
            "SELECT COUNT(*) FROM v_hmda_applications "
            "WHERE activity_year = :year",
            {"year": 2023},
            "activity_year_out_of_scope",
        ),
        (
            "SELECT COUNT(*) FROM v_hmda_applications "
            "WHERE activity_year = 2023",
            {},
            "activity_year_out_of_scope",
        ),
        (
            "SELECT COUNT(*) FROM v_hmda_applications "
            "WHERE county_name = :county",
            {"county": "Orange County"},
            "county_out_of_scope",
        ),
        (
            "SELECT COUNT(*) FROM v_hmda_applications "
            "WHERE county_code = :county_code",
            {"county_code": "06059"},
            "county_out_of_scope",
        ),
        (
            "SELECT COUNT(*) FROM v_hmda_applications "
            "WHERE county_name LIKE :county",
            {"county": "Orange%"},
            "scope_predicate_not_allowed",
        ),
        (
            "SELECT COUNT(*) FROM v_hmda_applications "
            "WHERE activity_year >= 2024",
            {},
            "scope_predicate_not_allowed",
        ),
    ],
)
def test_guardrails_reject_out_of_scope_or_ambiguous_scope_filters(
    policy, sql, parameters, code
):
    with pytest.raises(GuardrailError) as error:
        validate(
            sql,
            policy,
            parameters,
        )
    assert error.value.code == code


def test_guardrails_validate_limit_and_offset_as_bounded_integers(policy):
    validate(
        "SELECT row_id FROM v_hmda_applications LIMIT :limit OFFSET :offset",
        policy,
        {"limit": 10, "offset": 25},
    )

    with pytest.raises(GuardrailError, match="OFFSET must be a bounded integer"):
        validate(
            "SELECT row_id FROM v_hmda_applications LIMIT 10 OFFSET '25'",
            policy,
        )

    with pytest.raises(GuardrailError, match="OFFSET must be a bounded integer"):
        validate(
            "SELECT row_id FROM v_hmda_applications LIMIT 10 OFFSET -1",
            policy,
        )


def test_guardrails_allow_string_literals_but_keep_named_parameters_supported(policy):
    validated = validate(
        "SELECT COUNT(*) FROM v_hmda_applications "
        "WHERE derived_ethnicity = 'Hispanic or Latino'",
        policy,
    )
    assert "Hispanic or Latino" in validated.sql


def test_guardrails_allow_standard_sql_functions_and_deny_explicit_dangerous_ones(policy):
    validate(
        "SELECT GROUP_CONCAT(derived_ethnicity), JSON_TYPE('{}') "
        "FROM v_hmda_applications LIMIT 1",
        policy,
    )

    with pytest.raises(GuardrailError, match="explicitly denied") as error:
        validate(
            "SELECT READFILE('/tmp/example') FROM v_hmda_applications LIMIT 1",
            policy,
        )
    assert error.value.code == "unsafe_function"


def test_guardrails_allow_output_alias_in_ordering(policy):
    validated = validate(
        "SELECT county_name, COUNT(*) AS application_count "
        "FROM v_hmda_applications GROUP BY county_name "
        "ORDER BY application_count DESC LIMIT 10",
        policy,
    )
    assert validated.features["window_functions"] == 0


@pytest.mark.parametrize(
    ("sql", "parameters"),
    [
        (
            "SELECT CASE WHEN loan_amount_numeric > :threshold "
            "THEN :high ELSE :low END FROM v_hmda_applications LIMIT 10",
            {"threshold": 100, "high": "high", "low": "low"},
        ),
        (
            "SELECT IIF(loan_amount_numeric > :threshold, :high, :low) "
            "FROM v_hmda_applications LIMIT 10",
            {"threshold": 100, "high": 1, "low": 0},
        ),
        (
            "SELECT IFNULL(loan_amount_numeric, :fallback) "
            "FROM v_hmda_applications LIMIT 10",
            {"fallback": 0},
        ),
        (
            "SELECT TYPEOF(loan_amount_numeric), REPLACE(county_name, :old, :new) "
            "FROM v_hmda_applications LIMIT 10",
            {"old": " County", "new": ""},
        ),
        (
            "SELECT INSTR(county_name, :needle), LTRIM(county_name), "
            "RTRIM(county_name) FROM v_hmda_applications LIMIT 10",
            {"needle": "Los"},
        ),
        (
            "SELECT TIME(:timestamp), DATETIME(:timestamp), "
            "JULIANDAY(:timestamp) FROM v_hmda_applications LIMIT 1",
            {"timestamp": "2024-01-01"},
        ),
        (
            "SELECT CEIL(loan_amount_numeric), FLOOR(loan_amount_numeric), "
            "MOD(loan_amount_numeric, :divisor) "
            "FROM v_hmda_applications LIMIT 10",
            {"divisor": 10},
        ),
        (
            "SELECT TOTAL(loan_amount_numeric) FROM v_hmda_applications LIMIT 1",
            {},
        ),
        (
            "SELECT NTILE(:buckets) OVER (ORDER BY loan_amount_numeric), "
            "NTH_VALUE(loan_amount_numeric, :n) OVER (ORDER BY loan_amount_numeric), "
            "PERCENT_RANK() OVER (ORDER BY loan_amount_numeric), "
            "CUME_DIST() OVER (ORDER BY loan_amount_numeric) "
            "FROM v_hmda_applications LIMIT 10",
            {"buckets": 4, "n": 2},
        ),
    ],
)
def test_guardrails_allow_approved_analytical_functions(policy, sql, parameters):
    validate(sql, policy, parameters)

