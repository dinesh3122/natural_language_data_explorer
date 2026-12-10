"""SQLGlot-based validation for model-generated SQLite query plans."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError
from sqlglot.tokens import TokenType, Tokenizer

from ..providers.contract import QueryPlan, QueryPlanValidationError


APPLICATION_VIEW = "v_hmda_applications"

DEFAULT_ALLOWED_FUNCTIONS = frozenset(
    {
        "ABS",
        "AVG",
        "CAST",
        "COALESCE",
        "COUNT",
        "DATE",
        "DENSE_RANK",
        "FIRST_VALUE",
        "LAG",
        "LAST_VALUE",
        "LEAD",
        "LENGTH",
        "LOWER",
        "MAX",
        "MIN",
        "NULLIF",
        "RANK",
        "ROUND",
        "ROW_NUMBER",
        "STRFTIME",
        "SUBSTR",
        "SUM",
        "TRIM",
        "UPPER",
    }
)


class GuardrailError(QueryPlanValidationError):
    """Raised when generated SQL fails query-plan validation policy."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class GuardrailPolicy:
    """Bounded SQL policy; advanced SELECT constructs are enabled."""

    allowed_tables: frozenset[str] = frozenset({APPLICATION_VIEW})
    allowed_columns: frozenset[str] = frozenset()
    allowed_functions: frozenset[str] = DEFAULT_ALLOWED_FUNCTIONS
    max_sql_length: int = 10_000
    max_rows: int = 100
    max_joins: int = 3
    max_ctes: int = 5
    max_subquery_depth: int = 3
    max_window_functions: int = 5

    @classmethod
    def from_catalog(cls, catalog: Any, **overrides: Any) -> "GuardrailPolicy":
        return cls(
            allowed_columns=frozenset(catalog.queryable_columns),
            **overrides,
        )


@dataclass(frozen=True)
class ValidatedQuery:
    """A query plan that passed the SQL policy and may reach the executor."""

    sql: str
    parameters: Mapping[str, str | int | float | bool | None]
    ast: exp.Expression
    features: Mapping[str, int] = field(default_factory=dict)


def _reject(code: str, message: str) -> None:
    raise GuardrailError(code, message)


def _function_name(function: exp.Func) -> str:
    if isinstance(function, exp.Anonymous):
        return function.name.upper()
    return function.sql_name().upper()


def _cte_names(expression: exp.Expression) -> set[str]:
    return {
        cte.alias_or_name.lower()
        for cte in expression.find_all(exp.CTE)
        if cte.alias_or_name
    }


def _projection_aliases(expression: exp.Expression) -> set[str]:
    return {
        alias.alias.lower()
        for alias in expression.find_all(exp.Alias)
        if alias.alias
    }


def _is_ordering_alias_reference(column: exp.Column, aliases: set[str]) -> bool:
    """Allow SELECT aliases only where SQLite permits output-name lookup."""
    if column.name.lower() not in aliases:
        return False
    parent = column.parent
    while parent is not None and not isinstance(parent, exp.Select):
        if isinstance(parent, (exp.Ordered, exp.Group, exp.Having)):
            return True
        parent = parent.parent
    return False


def _subquery_depth(expression: exp.Expression) -> int:
    maximum = 0
    for subquery in expression.find_all(exp.Subquery):
        depth = 1
        parent = subquery.parent
        while parent is not None:
            if isinstance(parent, exp.Subquery):
                depth += 1
            parent = parent.parent
        maximum = max(maximum, depth)
    return maximum


def _is_scalar_aggregate(expression: exp.Select) -> bool:
    if expression.args.get("group") or expression.args.get("having"):
        return False
    projections = expression.expressions
    return bool(projections) and all(
        any(isinstance(node, exp.AggFunc) for node in projection.walk())
        for projection in projections
    )


def _limit_value(expression: exp.Select, parameters: Mapping[str, Any]) -> int | None:
    limit = expression.args.get("limit")
    if limit is None:
        return None
    value = limit.expression
    if isinstance(value, exp.Placeholder):
        if not value.name or value.name not in parameters:
            _reject("missing_parameter", "LIMIT references a missing parameter")
        raw_value = parameters[value.name]
    elif isinstance(value, exp.Literal) and not value.is_string:
        raw_value = value.this
    else:
        _reject("invalid_limit", "LIMIT must be a bounded integer or named parameter")
    try:
        parsed = int(raw_value)
    except (TypeError, ValueError):
        _reject("invalid_limit", "LIMIT must be a bounded integer")
    if parsed < 0:
        _reject("invalid_limit", "LIMIT cannot be negative")
    return parsed


def validate_query_plan(
    plan: QueryPlan,
    policy: GuardrailPolicy,
) -> ValidatedQuery:
    """Parse and validate a query plan without executing it."""
    if plan.kind != "query" or not plan.sql:
        _reject("not_executable", "Only query plans containing SQL are executable")
    sql = plan.sql.strip()
    if len(sql) > policy.max_sql_length:
        _reject("sql_too_long", "SQL exceeds the maximum permitted length")

    try:
        tokens = Tokenizer().tokenize(sql)
    except Exception as exc:  # SQLGlot tokenizer errors are safe policy failures.
        _reject("malformed_sql", "SQL could not be tokenized")
    if any(
        token.token_type == TokenType.COMMENT or bool(token.comments)
        for token in tokens
    ):
        _reject("comments_not_allowed", "SQL comments are not permitted")

    try:
        statements = sqlglot.parse(sql, read="sqlite")
    except ParseError as exc:
        _reject("malformed_sql", "SQL could not be parsed as SQLite")
    if len(statements) != 1:
        _reject("multiple_statements", "Only one SQL statement is permitted")
    ast = statements[0]
    if not isinstance(ast, exp.Select):
        _reject("statement_not_allowed", "Only SELECT statements are permitted")

    if any(isinstance(node, (exp.DML, exp.DDL, exp.Command)) for node in ast.walk()):
        _reject("write_statement", "Writes and DDL are not permitted")

    with_clause = ast.args.get("with_")
    ctes = list(ast.find_all(exp.CTE))
    if len(ctes) > policy.max_ctes:
        _reject("too_many_ctes", "Query exceeds the CTE limit")
    if with_clause is not None and with_clause.args.get("recursive"):
        _reject("recursive_cte_not_allowed", "Recursive CTEs are not permitted")

    joins = list(ast.find_all(exp.Join))
    if len(joins) > policy.max_joins:
        _reject("too_many_joins", "Query exceeds the join limit")
    for join in joins:
        if join.args.get("on") is None and join.args.get("using") is None:
            _reject("join_predicate_required", "Every join requires an ON or USING predicate")

    from_clause = ast.args.get("from_")
    if from_clause is not None and from_clause.expressions:
        _reject("implicit_cross_join", "Comma-separated cross joins are not permitted")

    subqueries = list(ast.find_all(exp.Subquery))
    depth = _subquery_depth(ast)
    if depth > policy.max_subquery_depth:
        _reject("subquery_too_deep", "Query exceeds the subquery nesting limit")

    windows = list(ast.find_all(exp.Window))
    if len(windows) > policy.max_window_functions:
        _reject("too_many_window_functions", "Query exceeds the window-function limit")

    cte_names = _cte_names(ast)
    allowed_tables = {table.lower() for table in policy.allowed_tables}
    for table in ast.find_all(exp.Table):
        table_name = table.name.lower()
        if table.db or table.catalog:
            _reject("qualified_table_not_allowed", "Database-qualified tables are not permitted")
        if table_name not in allowed_tables and table_name not in cte_names:
            _reject("unknown_table", f"Table is not allowlisted: {table.name}")

    aliases = _projection_aliases(ast)
    allowed_columns = {column.lower() for column in policy.allowed_columns}
    for column in ast.find_all(exp.Column):
        if column.name == "*":
            continue
        name = column.name.lower()
        if name not in allowed_columns and not _is_ordering_alias_reference(column, aliases):
            _reject("unknown_column", f"Column is not allowlisted: {column.name}")

    for function in ast.find_all(exp.Func):
        name = _function_name(function)
        if name not in policy.allowed_functions:
            _reject("unsafe_function", f"Function is not allowlisted: {name}")

    parameters = dict(plan.parameters)
    placeholders = set()
    for placeholder in ast.find_all(exp.Placeholder):
        if not placeholder.name:
            _reject("positional_parameter_not_allowed", "Use named parameters only")
        placeholders.add(placeholder.name)
    missing = placeholders - set(parameters)
    unused = set(parameters) - placeholders
    if missing:
        _reject("missing_parameter", f"Missing SQL parameters: {sorted(missing)}")
    if unused:
        _reject("unused_parameter", f"Unused SQL parameters: {sorted(unused)}")

    for literal in ast.find_all(exp.Literal):
        if isinstance(literal.parent, (exp.Limit, exp.Offset)):
            continue
        _reject("literal_must_be_parameterized", "SQL values must use named parameters")

    limit = _limit_value(ast, parameters)
    if limit is None and not _is_scalar_aggregate(ast):
        _reject("unbounded_result", "A non-aggregate query requires a bounded LIMIT")
    if limit is not None and limit > policy.max_rows:
        _reject("result_limit_exceeded", "LIMIT exceeds the result-row budget")

    return ValidatedQuery(
        sql=sql,
        parameters=parameters,
        ast=ast,
        features={
            "joins": len(joins),
            "ctes": len(ctes),
            "subqueries": len(subqueries),
            "window_functions": len(windows),
        },
    )
