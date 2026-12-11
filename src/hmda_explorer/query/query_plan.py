"""Structured query-plan schema, model-output parsing, and validation."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any, Literal, Mapping

from jsonschema import Draft202012Validator, ValidationError

from ..providers.contract import QueryPlanValidationError


Scalar = str | int | float | bool | None
QueryKind = Literal["query", "clarification", "refusal"]
CHOICE_OPERATIONS = ("field", "mean", "median", "sum", "count", "minimum", "maximum")

QUERY_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "kind",
        "sql",
        "parameters",
        "assumptions",
        "confidence",
        "clarification",
        "refusal_reason",
    ],
    "properties": {
        "kind": {
            "type": "string",
            "enum": ["query", "clarification", "refusal"],
        },
        "sql": {"type": ["string", "null"]},
        "parameters": {
            "type": "object",
            "additionalProperties": {
                "type": ["string", "number", "boolean", "null"]
            },
        },
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": ["number", "null"], "minimum": 0, "maximum": 1},
        "clarification": {"type": ["string", "null"]},
        "choices": {
            "type": "array", "maxItems": 3, "uniqueItems": True,
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["field", "operation"],
                "properties": {
                    "field": {"type": "string", "minLength": 1, "maxLength": 128},
                    "operation": {"enum": list(CHOICE_OPERATIONS)},
                },
            },
        },
        "refusal_reason": {"type": ["string", "null"]},
    },
}


def validate_query_plan_json(value: Any) -> None:
    """Validate the exact JSON shape required from a model provider."""
    try:
        Draft202012Validator(QUERY_PLAN_JSON_SCHEMA).validate(value)
    except ValidationError as exc:
        path = ".".join(str(part) for part in exc.absolute_path)
        location = f" at {path}" if path else ""
        raise QueryPlanValidationError(
            f"Query-plan JSON schema validation failed{location}: {exc.message}"
        ) from exc


@dataclass(frozen=True)
class QueryPlan:
    """Structured model output before SQL guardrails and execution."""

    kind: QueryKind
    sql: str | None = None
    parameters: Mapping[str, Scalar] = field(default_factory=dict)
    assumptions: tuple[str, ...] = ()
    # Directly constructed test/static plans retain the legacy trusted default;
    # provider JSON must include an explicit confidence value through the schema.
    confidence: float | None = 1.0
    clarification: str | None = None
    refusal_reason: str | None = None
    choices: tuple[Mapping[str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.choices:
            if self.kind != "clarification":
                raise QueryPlanValidationError("Only clarifications can offer field choices")
            try:
                Draft202012Validator(QUERY_PLAN_JSON_SCHEMA["properties"]["choices"]).validate(list(self.choices))
            except ValidationError as exc:
                raise QueryPlanValidationError(f"Invalid clarification choices: {exc.message}") from exc
        if not isinstance(self.kind, str) or self.kind not in {
            "query",
            "clarification",
            "refusal",
        }:
            raise QueryPlanValidationError(
                f"Unsupported query-plan kind: {self.kind!r}"
            )
        if any(not isinstance(key, str) or not key for key in self.parameters):
            raise QueryPlanValidationError(
                "Query parameters must have non-empty string names"
            )
        for value in self.parameters.values():
            if not isinstance(value, (str, int, float, bool)) and value is not None:
                raise QueryPlanValidationError(
                    "Query parameters must be scalar JSON values"
                )
        if self.confidence is not None:
            if (
                isinstance(self.confidence, bool)
                or not isinstance(self.confidence, (int, float))
                or not math.isfinite(float(self.confidence))
                or not 0 <= float(self.confidence) <= 1
            ):
                raise QueryPlanValidationError(
                    "Query confidence must be a number between 0 and 1"
                )
        if any(
            not isinstance(item, str) or not item.strip()
            for item in self.assumptions
        ):
            raise QueryPlanValidationError(
                "Query assumptions must be non-empty strings"
            )

        if self.kind == "query":
            if not self.sql or not self.sql.strip():
                raise QueryPlanValidationError("A query plan requires SQL")
            if self.confidence is None:
                raise QueryPlanValidationError(
                    "A generated query plan requires confidence"
                )
            if self.clarification or self.refusal_reason:
                raise QueryPlanValidationError(
                    "A query plan cannot include clarification/refusal text"
                )
        elif self.kind == "clarification":
            if not self.clarification or not self.clarification.strip():
                raise QueryPlanValidationError(
                    "A clarification plan requires clarification text"
                )
            if self.sql or self.parameters or self.refusal_reason:
                raise QueryPlanValidationError(
                    "A clarification plan cannot include SQL, parameters, or refusal text"
                )
        elif self.kind == "refusal":
            if not self.refusal_reason or not self.refusal_reason.strip():
                raise QueryPlanValidationError(
                    "A refusal plan requires a refusal reason"
                )
            if self.sql or self.parameters or self.clarification:
                raise QueryPlanValidationError(
                    "A refusal plan cannot include SQL, parameters, or clarification text"
                )

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, Any]) -> "QueryPlan":
        if not isinstance(mapping, Mapping):
            raise QueryPlanValidationError("Query plan must be a JSON object")
        allowed = {
            "kind",
            "sql",
            "parameters",
            "assumptions",
            "confidence",
            "clarification",
            "choices",
            "refusal_reason",
        }
        unknown = set(mapping) - allowed
        if unknown:
            raise QueryPlanValidationError(
                f"Unknown query-plan fields: {sorted(unknown)}"
            )

        kind = mapping.get("kind")
        parameters = mapping.get("parameters", {})
        assumptions = mapping.get("assumptions", [])
        choices = mapping.get("choices", [])
        if not isinstance(choices, (list, tuple)):
            raise QueryPlanValidationError("Clarification choices must be an array")
        if not isinstance(parameters, Mapping):
            raise QueryPlanValidationError("Query-plan parameters must be an object")
        if not isinstance(assumptions, (list, tuple)):
            raise QueryPlanValidationError("Query-plan assumptions must be an array")
        return cls(
            kind=kind,
            sql=mapping.get("sql"),
            parameters=dict(parameters),
            assumptions=tuple(assumptions),
            confidence=(
                mapping.get("confidence")
                if "confidence" in mapping
                else 1.0 if kind == "query" else None
            ),
            clarification=mapping.get("clarification"),
            refusal_reason=mapping.get("refusal_reason"),
            choices=tuple(choices),
        )

    def to_mapping(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "sql": self.sql,
            "parameters": dict(self.parameters),
            "assumptions": list(self.assumptions),
            "confidence": self.confidence,
            "clarification": self.clarification,
            "choices": list(self.choices),
            "refusal_reason": self.refusal_reason,
        }


def parse_query_plan_output(
    raw_output: Any,
    *,
    provider_name: str,
) -> tuple[QueryPlan, str]:
    """Parse and semantically validate provider-independent model output."""
    provider_label = {"ollama": "Ollama", "openai": "OpenAI"}.get(
        provider_name, provider_name
    )
    if not isinstance(raw_output, str) or not raw_output.strip():
        raise QueryPlanValidationError(
            f"{provider_label} response did not contain model output"
        )
    try:
        output = json.loads(raw_output)
    except json.JSONDecodeError as exc:
        raise QueryPlanValidationError(
            f"{provider_label} model output was not valid JSON"
        ) from exc
    validate_query_plan_json(output)
    try:
        return QueryPlan.from_mapping(output), raw_output
    except QueryPlanValidationError:
        # Some models recognize ambiguity but leave kind="query" and SQL in
        # the object. Convert that specific response to a non-executable
        # clarification instead of surfacing a confusing contract error or
        # risking execution of SQL the model itself said was ambiguous.
        if (
            output.get("kind") == "query"
            and isinstance(output.get("clarification"), str)
            and output["clarification"].strip()
            and output.get("refusal_reason") in {None, ""}
        ):
            normalized = dict(output)
            normalized.update(
                kind="clarification",
                sql=None,
                parameters={},
                refusal_reason=None,
            )
            return QueryPlan.from_mapping(normalized), raw_output
        raise
