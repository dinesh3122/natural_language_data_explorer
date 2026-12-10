import sqlite3

import pytest

from hmda_explorer.query.query_plan import QueryPlan
from hmda_explorer.query.executor import ExecutionError, ReadOnlyExecutor
from hmda_explorer.query.guardrails import (
    GuardrailPolicy,
    ValidatedQuery,
    validate_query_plan,
)


def database(tmp_path):
    path = tmp_path / "fixture.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE v_hmda_applications (row_id INTEGER, county_name TEXT, amount REAL)"
        )
        connection.executemany(
            "INSERT INTO v_hmda_applications VALUES (?, ?, ?)",
            [(1, "Los Angeles County", 100.0), (2, "Santa Barbara County", 200.0)],
        )
        connection.commit()
    return path


def validated(sql: str, *, max_rows: int = 100) -> ValidatedQuery:
    policy = GuardrailPolicy(
        allowed_columns=frozenset({"row_id", "county_name", "amount"}),
        max_rows=max_rows,
    )
    return validate_query_plan(QueryPlan(kind="query", sql=sql), policy)


def test_executor_returns_columns_rows_and_metadata(tmp_path):
    result = ReadOnlyExecutor(database(tmp_path)).execute(
        validated(
            "SELECT county_name, SUM(amount) AS total "
            "FROM v_hmda_applications GROUP BY county_name LIMIT 10"
        )
    )

    assert result.columns == ("county_name", "total")
    assert len(result.rows) == 2
    assert result.returned_row_count == 2
    assert result.truncated is False
    assert result.elapsed_ms >= 0


def test_executor_enforces_row_budget_and_reports_truncation(tmp_path):
    result = ReadOnlyExecutor(database(tmp_path), max_rows=1).execute(
        validated("SELECT row_id FROM v_hmda_applications LIMIT 10")
    )

    assert result.returned_row_count == 1
    assert result.truncated is True


def test_executor_connection_is_read_only(tmp_path):
    query = ValidatedQuery(
        sql="INSERT INTO v_hmda_applications VALUES (3, 'x', 1)",
        parameters={},
        ast=None,
    )

    with pytest.raises(ExecutionError):
        ReadOnlyExecutor(database(tmp_path)).execute(query)


def test_executor_reports_missing_database_as_execution_error(tmp_path):
    query = validated("SELECT row_id FROM v_hmda_applications LIMIT 1")

    with pytest.raises(ExecutionError) as error:
        ReadOnlyExecutor(tmp_path / "missing.sqlite3").execute(query)

    assert error.value.sql == query.sql

