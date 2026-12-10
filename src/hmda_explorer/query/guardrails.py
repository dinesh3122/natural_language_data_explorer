"""SQLGlot-based validation for model-generated SQLite query plans."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError
from sqlglot.tokens import TokenType, Tokenizer

from ..providers.contract import QueryPlanValidationError
from .query_plan import QueryPlan


APPLICATION_VIEW = "v_hmda_applications"

DEFAULT_DENIED_FUNCTIONS = frozenset(
    {
        "EVAL",
        "EXEC",
        "LOAD_EXTENSION",
        "OPEN",
        "READFILE",
        "SHELL",
        "SYSTEM",
        "WRITEFILE",
    }
)

DEFAULT_ACTIVITY_YEAR = 2024
DEFAULT_COUNTY_NAMES = frozenset(
    {"Los Angeles County", "Santa Barbara County"}
)
DEFAULT_COUNTY_CODES = frozenset({"06037", "06083"})


class GuardrailError(QueryPlanValidationError):
    """Raised when generated SQL fails query-plan validation policy."""

    def __init__(self, code: str, message: str, *, sql: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.sql = sql


@dataclass(frozen=True)
class GuardrailPolicy:
    """Bounded SQL policy; advanced SELECT constructs are enabled."""

    allowed_tables: frozenset[str] = frozenset({APPLICATION_VIEW})
    allowed_columns: frozenset[str] = frozenset()
    # ``None`` means standard SQLite functions are accepted and only the
    # explicit dangerous-function denylist applies. Callers may still provide
    # an allowlist for a stricter deployment profile.
    allowed_functions: frozenset[str] | None = None
    denied_functions: frozenset[str] = DEFAULT_DENIED_FUNCTIONS
    max_sql_length: int = 10_000
    max_rows: int = 100
    max_offset: int = 10_000
    max_joins: int = 3
    max_ctes: int = 5
    max_subquery_depth: int = 3
    max_window_functions: int = 5
    hidden_coded_columns: frozenset[str] = frozenset()
    label_companions: Mapping[str, str] = field(default_factory=dict)
    activity_year: int = DEFAULT_ACTIVITY_YEAR
    allowed_county_names: frozenset[str] = DEFAULT_COUNTY_NAMES
    allowed_county_codes: frozenset[str] = DEFAULT_COUNTY_CODES

    @classmethod
    def from_catalog(cls, catalog: Any, **overrides: Any) -> "GuardrailPolicy":
        hidden_coded_columns = frozenset(
            str(name).lower() for name in catalog.scope["code_label_fields"]
        )
        label_companions = {
            str(name).lower(): f"{name}_label"
            for name in catalog.scope["code_label_fields"]
        }
        return cls(
            allowed_columns=frozenset(catalog.queryable_columns),
            hidden_coded_columns=hidden_coded_columns,
            label_companions=label_companions,
            activity_year=int(catalog.manifest["scope"]["activity_year"]),
            allowed_county_names=frozenset(
                str(county["name"])
                for county in catalog.manifest["scope"].get("counties", ())
            ),
            allowed_county_codes=frozenset(
                str(county["fips"])
                for county in catalog.manifest["scope"].get("counties", ())
            ),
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


def _value_from_literal_or_parameter(
    expression: exp.Expression,
    parameters: Mapping[str, Any],
) -> tuple[bool, Any]:
    if isinstance(expression, exp.Placeholder):
        if expression.name in parameters:
            return True, parameters[expression.name]
        return False, None
    if isinstance(expression, exp.Literal):
        return True, expression.this
    return False, None


def _scope_domain(column_name: str, policy: GuardrailPolicy) -> frozenset[str] | None:
    if column_name == "activity_year":
        return frozenset({str(policy.activity_year)})
    if column_name == "county_name":
        return policy.allowed_county_names
    if column_name == "county_code":
        return policy.allowed_county_codes
    return None


def _normalize_activity_year(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _scope_value_is_allowed(
    column_name: str,
    value: Any,
    policy: GuardrailPolicy,
) -> bool:
    if column_name == "activity_year":
        return _normalize_activity_year(value) == policy.activity_year
    domain = _scope_domain(column_name, policy)
    return isinstance(value, str) and value in (domain or frozenset())


def _scope_columns(expression: exp.Expression, policy: GuardrailPolicy) -> list[exp.Column]:
    scope_names = {"activity_year", "county_name", "county_code"}
    return [
        column
        for column in expression.find_all(exp.Column)
        if column.name.lower() in scope_names
    ]


def _under_negation(expression: exp.Expression) -> bool:
    parent = expression.parent
    while parent is not None and not isinstance(parent, exp.Select):
        if isinstance(parent, exp.Not):
            return True
        parent = parent.parent
    return False


def _validate_scope_value(
    column_name: str,
    value_expression: exp.Expression,
    parameters: Mapping[str, Any],
    policy: GuardrailPolicy,
) -> None:
    present, value = _value_from_literal_or_parameter(value_expression, parameters)
    if not present:
        _reject(
            "scope_predicate_not_allowed",
            f"Scope filters on {column_name} must use a literal or named parameter",
        )
    if not _scope_value_is_allowed(column_name, value, policy):
        if column_name == "activity_year":
            _reject(
                "activity_year_out_of_scope",
                f"Only activity year {policy.activity_year} is available",
            )
        _reject(
            "county_out_of_scope",
            "Only Los Angeles and Santa Barbara counties are available",
        )


def _validate_scope_predicates(
    ast: exp.Expression,
    parameters: Mapping[str, Any],
    policy: GuardrailPolicy,
) -> None:
    """Keep explicit activity-year and county predicates inside dataset scope."""
    predicates = tuple(ast.find_all(exp.Predicate))
    for predicate in predicates:
        columns = _scope_columns(predicate, policy)
        if not columns:
            continue
        if _under_negation(predicate):
            _reject(
                "scope_predicate_not_allowed",
                "Dataset scope filters cannot be negated",
            )

        if isinstance(predicate, exp.Is):
            # NULL checks do not introduce an out-of-scope year or county.
            continue

        if isinstance(predicate, exp.EQ):
            left, right = predicate.left, predicate.right
            scope_column = next(
                (
                    column
                    for column in (left, right)
                    if isinstance(column, exp.Column)
                    and column.name.lower() in {"activity_year", "county_name", "county_code"}
                ),
                None,
            )
            if scope_column is None:
                continue
            other = right if scope_column is left else left
            if isinstance(other, exp.Column):
                continue
            _validate_scope_value(
                scope_column.name.lower(), other, parameters, policy
            )
            continue

        if isinstance(predicate, exp.In):
            target = predicate.this
            if not isinstance(target, exp.Column):
                continue
            column_name = target.name.lower()
            if column_name not in {"activity_year", "county_name", "county_code"}:
                continue
            if not predicate.expressions:
                _reject(
                    "scope_predicate_not_allowed",
                    f"Scope filters on {column_name} require explicit values",
                )
            for value_expression in predicate.expressions:
                _validate_scope_value(
                    column_name, value_expression, parameters, policy
                )
            continue

        _reject(
            "scope_predicate_not_allowed",
            "Activity year and county filters must use equality or IN predicates",
        )


def _bounded_integer_clause(
    expression: exp.Select,
    clause_name: str,
    parameters: Mapping[str, Any],
    *,
    maximum: int,
    too_large_code: str,
) -> int | None:
    clause = expression.args.get(clause_name)
    if clause is None:
        return None
    value = clause.expression
    if isinstance(value, exp.Placeholder):
        if not value.name or value.name not in parameters:
            _reject("missing_parameter", f"{clause_name.upper()} references a missing parameter")
        raw_value = parameters[value.name]
    elif isinstance(value, exp.Literal) and not value.is_string:
        raw_value = value.this
    else:
        _reject(
            f"invalid_{clause_name}",
            f"{clause_name.upper()} must be a bounded integer or named parameter",
        )
    try:
        parsed = int(raw_value)
    except (TypeError, ValueError):
        _reject(f"invalid_{clause_name}", f"{clause_name.upper()} must be a bounded integer")
    if parsed < 0:
        _reject(f"invalid_{clause_name}", f"{clause_name.upper()} cannot be negative")
    if parsed > maximum:
        _reject(
            too_large_code,
            f"{clause_name.upper()} exceeds its maximum permitted value",
        )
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
        if name in policy.hidden_coded_columns:
            companion = policy.label_companions.get(name, f"{name}_label")
            _reject(
                "coded_column_not_queryable",
                f"Raw coded column is not queryable: {column.name}; use {companion}",
            )
        if name not in allowed_columns and not _is_ordering_alias_reference(column, aliases):
            _reject("unknown_column", f"Column is not allowlisted: {column.name}")

    for function in ast.find_all(exp.Func):
        name = _function_name(function)
        if name in policy.denied_functions:
            _reject("unsafe_function", f"Function is explicitly denied: {name}")
        if policy.allowed_functions is not None and name not in policy.allowed_functions:
            _reject("function_not_allowed", f"Function is not allowlisted: {name}")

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

    _validate_scope_predicates(ast, parameters, policy)

    limit = _bounded_integer_clause(
        ast,
        "limit",
        parameters,
        maximum=policy.max_rows,
        too_large_code="result_limit_exceeded",
    )
    _bounded_integer_clause(
        ast,
        "offset",
        parameters,
        maximum=policy.max_offset,
        too_large_code="offset_exceeded",
    )
    if limit is None and not _is_scalar_aggregate(ast):
        _reject("unbounded_result", "A non-aggregate query requires a bounded LIMIT")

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
