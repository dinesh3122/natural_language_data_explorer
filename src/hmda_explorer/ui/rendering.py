"""Streamlit rendering helpers kept separate for focused testing."""

from __future__ import annotations

from typing import Any, Mapping

import sqlglot
from sqlglot.errors import ParseError


def dataset_coverage() -> str:
    return "2024 HMDA applications from Los Angeles and Santa Barbara counties, California"


def table_rows(response: Mapping[str, Any]) -> list[dict[str, Any]]:
    columns = response.get("columns") or []
    rows = response.get("rows") or []
    return [dict(zip(columns, row)) for row in rows]


def format_sql_for_display(sql: Any) -> str:
    """Pretty-print SQL for the UI without changing the executable SQL."""
    if not isinstance(sql, str) or not sql.strip():
        return "No SQL was generated."
    try:
        return sqlglot.parse_one(sql, read="sqlite").sql(
            dialect="sqlite",
            pretty=True,
        )
    except (ParseError, ValueError):
        # Failed SQL is still useful for diagnostics; preserve it verbatim if
        # the display formatter cannot parse it.
        return sql


def render_response(st: Any, response: Mapping[str, Any]) -> None:
    """Render one API response in a chat assistant message."""
    kind = response.get("kind")
    answer = response.get("answer")
    if answer:
        st.markdown(str(answer))

    if kind == "query":
        rows = table_rows(response)
        if rows:
            st.dataframe(rows, use_container_width=True, hide_index=True)
        elif response.get("returned_row_count") == 0:
            st.info("No matching records were found.")

        with st.expander("Generated SQL"):
            st.code(format_sql_for_display(response.get("sql")), language="sql")

        with st.expander("Parameters and assumptions"):
            parameters = response.get("parameters") or {}
            assumptions = response.get("assumptions") or []
            if parameters:
                st.json(parameters)
            else:
                st.caption("No bound parameters.")
            if assumptions:
                st.markdown("**Assumptions**")
                for assumption in assumptions:
                    st.markdown(f"- {assumption}")

        if response.get("truncated"):
            st.warning("The displayed results were truncated by the result budget.")
    elif kind == "clarification":
        st.info("Please clarify the question before querying the data.")
    elif kind == "refusal":
        st.warning("This request cannot be answered safely from the available data.")


def render_error(st: Any, error: Exception) -> None:
    st.error(str(error))
    sql = getattr(error, "sql", None)
    if sql:
        error_type = getattr(error, "error_type", None)
        label = (
            "Rejected SQL (not executed)"
            if error_type == "query_plan_validation"
            else "SQL associated with failure"
        )
        with st.expander(label):
            st.code(format_sql_for_display(sql), language="sql")


def render_readiness(st: Any, readiness: Mapping[str, Any]) -> None:
    status = readiness.get("status")
    if status == "ready":
        st.success("API and data services are ready.")
    else:
        st.warning("The API is not ready.")
    for name, check in (readiness.get("checks") or {}).items():
        if not isinstance(check, Mapping):
            continue
        available = "ready" if check.get("available") else "unavailable"
        message = check.get("message")
        detail = f" — {message}" if message else ""
        st.caption(f"{name}: {available}{detail}")
