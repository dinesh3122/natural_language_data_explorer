import pytest

from hmda_explorer.providers.contract import QueryPlanValidationError
from hmda_explorer.query.query_plan import QueryPlan
from hmda_explorer.query.guardrails import (
    GuardrailError,
    GuardrailPolicy,
    QuestionValidationError,
    validate_query_plan,
    validate_question,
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
        ("INSERT INTO v_hmda_applications VALUES (1)", "statement_not_allowed"),
        ("UPDATE v_hmda_applications SET x = 1", "statement_not_allowed"),
        ("DELETE FROM v_hmda_applications", "statement_not_allowed"),
        ("DROP TABLE v_hmda_applications", "statement_not_allowed"),
        ("ALTER TABLE v_hmda_applications ADD COLUMN x", "statement_not_allowed"),
        ("CREATE TABLE copied (x INTEGER)", "statement_not_allowed"),
        ("MERGE INTO v_hmda_applications USING other ON 1 = 1", "malformed_sql"),
        ("PRAGMA user_version", "statement_not_allowed"),
        ("SELECT * FROM unknown_table LIMIT 1", "unknown_table"),
        (
            "SELECT * FROM v_hmda_applications -- bypass\nLIMIT 1",
            "comments_not_allowed",
        ),
        ("SELECT LOAD_EXTENSION(:name) FROM v_hmda_applications LIMIT 1", "unsafe_function"),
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
            "SELECT * FROM v_hmda_applications WHERE county_name = :county LIMIT 1",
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
        "applied_limit": 0,
    }


def test_guardrails_apply_maximum_limit_to_unbounded_reads(policy):
    validated = validate("SELECT * FROM v_hmda_applications", policy)
    assert validated.sql.endswith("LIMIT 100")
    assert validated.features["applied_limit"] == 1


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("SELECT * FROM v_hmda_applications FOR UPDATE", "locking_read"),
        ("SELECT * INTO copied FROM v_hmda_applications", "mutating_read"),
        ("SELECT * FROM sqlite_master LIMIT 1", "system_catalog"),
        ("SELECT * FROM pg_catalog.pg_tables LIMIT 1", "system_catalog"),
        ("SELECT * FROM information_schema.tables LIMIT 1", "system_catalog"),
        ("PRAGMA user_version", "statement_not_allowed"),
        ("SELECT * FROM v_hmda_applications; DELETE FROM v_hmda_applications", "multiple_statements"),
    ],
)
def test_guardrails_reject_mutation_catalog_and_smuggling_shapes(policy, sql, code):
    with pytest.raises(GuardrailError) as error:
        validate(sql, policy)
    assert error.value.code == code


@pytest.mark.parametrize("function_name", [
    "readfile", "writefile", "shell", "system", "dblink", "pg_sleep", "sleep",
    "pg_read_file", "pg_terminate_backend", "xp_cmdshell",
])
def test_guardrails_reject_dangerous_function_families(policy, function_name):
    with pytest.raises(GuardrailError) as error:
        validate(
            f"SELECT {function_name}('x') FROM v_hmda_applications LIMIT 1",
            policy,
        )
    assert error.value.code == "unsafe_function"


def test_guardrails_reject_sql_smuggling_and_malformed_sql(policy):
    for sql, code in (("SELECT\x00 * FROM v_hmda_applications", "sql_smuggling"),
                      ("SELECT /* hidden */ * FROM v_hmda_applications LIMIT 1", "comments_not_allowed"),
                      ("SELECT * FROM v_hmda_applications WHERE ( LIMIT 1", "malformed_sql")):
        with pytest.raises(GuardrailError) as error:
            validate(sql, policy)
        assert error.value.code == code


def test_guardrails_validate_user_questions():
    assert validate_question("  How many applications?  ") == "How many applications?"
    with pytest.raises(QuestionValidationError) as error:
        validate_question("x" * 11, max_length=10)
    assert error.value.code == "question_too_long"
    with pytest.raises(QuestionValidationError):
        validate_question("what\x00about the data?")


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


def test_guardrails_allow_known_columns_without_domain_checks(policy):
    validate(
        'SELECT "applicant_ethnicity-1_label" FROM v_hmda_applications LIMIT 1',
        policy,
    )


def test_guardrails_reject_unknown_columns(policy):
    with pytest.raises(GuardrailError) as error:
        validate("SELECT co FROM v_hmda_applications LIMIT 1", policy)

    assert error.value.code == "unknown_column"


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
    ],
)
def test_guardrails_allow_only_in_scope_year_and_counties(
    policy, sql, parameters
):
    validate(sql, policy, parameters)


@pytest.mark.parametrize("condition", ["county_name IS NOT NULL", "activity_year IS NULL"])
def test_scope_columns_allow_direct_null_checks(policy, condition):
    validate(f"SELECT COUNT(*) FROM v_hmda_applications WHERE {condition}", policy)


@pytest.mark.parametrize(
    ("sql", "parameters", "code"),
    [
        (
            "SELECT COUNT(*) FROM v_hmda_applications "
            "WHERE county_name IS NOT NULL AND activity_year = :year",
            {"year": 2022},
            "activity_year_out_of_scope",
        ),
        (
            "SELECT COUNT(*) FROM v_hmda_applications WHERE NOT county_name = :county",
            {"county": "Los Angeles County"},
            "scope_predicate_not_allowed",
        ),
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


def test_guardrails_validate_result_limit(policy):
    validate(
        "SELECT row_id FROM v_hmda_applications LIMIT :limit OFFSET :offset",
        policy,
        {"limit": 10, "offset": 25},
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

