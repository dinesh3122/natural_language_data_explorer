"""Provider contracts and initial provider selection boundary.

Provider-specific HTTP/model behavior belongs in adapter modules. This module
defines the stable request/response interface and the small initial provider
selection function. SQL safety and execution remain downstream responsibilities.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import time
from typing import Any, Callable, Literal, Mapping

from jsonschema import Draft202012Validator, ValidationError


Scalar = str | int | float | bool | None
QueryKind = Literal["query", "clarification", "refusal"]

QUERY_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "kind",
        "sql",
        "parameters",
        "assumptions",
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
        "clarification": {"type": ["string", "null"]},
        "refusal_reason": {"type": ["string", "null"]},
    },
}


class ContractError(ValueError):
    """Raised when a provider request or response violates the contract."""


class QueryPlanValidationError(ContractError):
    """Raised when provider output cannot form a valid query plan."""


class ProviderError(RuntimeError):
    """Raised when a provider cannot produce a result."""


class ProviderTransportError(ProviderError):
    """Raised when a provider request fails at the transport layer."""


class ProviderTimeoutError(ProviderError):
    """Raised when a provider request exceeds its timeout."""


class ProviderConfigurationError(ProviderError):
    """Raised when provider configuration cannot produce a valid request."""


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{name} must be a non-empty string")
    return value.strip()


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
    clarification: str | None = None
    refusal_reason: str | None = None

    def __post_init__(self) -> None:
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
        if any(not isinstance(item, str) or not item.strip() for item in self.assumptions):
            raise QueryPlanValidationError(
                "Query assumptions must be non-empty strings"
            )

        if self.kind == "query":
            if not self.sql or not self.sql.strip():
                raise QueryPlanValidationError("A query plan requires SQL")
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
            "clarification",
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
        if not isinstance(parameters, Mapping):
            raise QueryPlanValidationError("Query-plan parameters must be an object")
        if not isinstance(assumptions, (list, tuple)):
            raise QueryPlanValidationError("Query-plan assumptions must be an array")
        return cls(
            kind=kind,
            sql=mapping.get("sql"),
            parameters=dict(parameters),
            assumptions=tuple(assumptions),
            clarification=mapping.get("clarification"),
            refusal_reason=mapping.get("refusal_reason"),
        )

    def to_mapping(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "sql": self.sql,
            "parameters": dict(self.parameters),
            "assumptions": list(self.assumptions),
            "clarification": self.clarification,
            "refusal_reason": self.refusal_reason,
        }


@dataclass(frozen=True)
class ProviderRequest:
    """Provider input containing only the curated schema contract."""

    request_id: str
    question: str
    schema_version: str
    schema: tuple[Mapping[str, Any], ...]
    dialect: str = "sqlite"
    response_format: str = "query_plan_v1"
    max_result_rows: int = 100

    def __post_init__(self) -> None:
        _require_text(self.request_id, "request_id")
        _require_text(self.question, "question")
        _require_text(self.schema_version, "schema_version")
        if self.dialect != "sqlite":
            raise ContractError("Only the SQLite dialect is currently supported")
        if self.response_format != "query_plan_v1":
            raise ContractError("Unsupported provider response format")
        if self.max_result_rows <= 0:
            raise ContractError("max_result_rows must be positive")
        if not self.schema:
            raise ContractError("Provider requests require a non-empty curated schema")

    @classmethod
    def from_catalog(
        cls,
        request_id: str,
        question: str,
        catalog: Any,
        *,
        max_result_rows: int = 100,
    ) -> "ProviderRequest":
        return cls(
            request_id=request_id,
            question=question,
            schema=tuple(catalog.prompt_schema()),
            schema_version=str(catalog.manifest["manifest_version"]),
            max_result_rows=max_result_rows,
        )


@dataclass(frozen=True)
class ProviderHealth:
    provider: str
    model: str
    available: bool
    message: str = ""


@dataclass(frozen=True)
class ProviderResult:
    request_id: str
    provider: str
    model: str
    plan: QueryPlan
    latency_ms: float | None = None
    usage: Mapping[str, int] = field(default_factory=dict)
    raw_output: str | None = None
    expected_request_id: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.request_id, "request_id")
        _require_text(self.provider, "provider")
        _require_text(self.model, "model")
        if self.expected_request_id is not None and self.request_id != self.expected_request_id:
            raise ContractError("Provider result request_id does not match the request")
        if self.latency_ms is not None and self.latency_ms < 0:
            raise ContractError("latency_ms cannot be negative")


class LLMProvider(ABC):
    """Interface implemented by Ollama, hosted, or test providers later."""

    provider_name: str
    model_name: str

    @abstractmethod
    def generate(self, provider_request: ProviderRequest) -> ProviderResult:
        """Generate a structured query plan; do not execute SQL here."""
        raise NotImplementedError

    @abstractmethod
    def health(self) -> ProviderHealth:
        """Return availability without making a query-generation request."""
        raise NotImplementedError


class RetryingProvider(LLMProvider):
    """Apply one shared retry policy to every provider implementation."""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        max_retries: int = 3,
        backoff_seconds: float = 0.25,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        if max_retries < 0:
            raise ContractError("max_retries cannot be negative")
        if backoff_seconds < 0:
            raise ContractError("backoff_seconds cannot be negative")
        self.provider = provider
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self._sleeper = sleeper

    @property
    def provider_name(self) -> str:
        return self.provider.provider_name

    @property
    def model_name(self) -> str:
        return self.provider.model_name

    def generate(self, provider_request: ProviderRequest) -> ProviderResult:
        """Retry provider failures three times by default, then re-raise."""
        for attempt in range(self.max_retries + 1):
            try:
                return self.provider.generate(provider_request)
            except (ProviderTransportError, ProviderTimeoutError):
                if attempt >= self.max_retries:
                    raise
                self._sleeper(self.backoff_seconds * (2**attempt))
        raise AssertionError("retry loop exited without a provider result")

    def health(self) -> ProviderHealth:
        """Run health once so outages are reported promptly."""
        return self.provider.health()


def create_provider(settings: Any | None = None) -> LLMProvider:
    """Create the configured provider without changing the contract per model.

    Model changes within a provider are configuration-only. Adding a provider
    requires an adapter module implementing ``LLMProvider`` and a registration
    branch here until this initial selector needs to be split out.
    """
    from ..config import ProviderSettings, load_provider_settings

    if settings is None:
        settings = load_provider_settings()
    if not isinstance(settings, ProviderSettings):
        raise ProviderConfigurationError("create_provider requires ProviderSettings")

    if settings.provider == "ollama":
        from .ollama import OllamaProvider

        return RetryingProvider(
            OllamaProvider(settings),
            max_retries=settings.max_retries,
            backoff_seconds=settings.retry_backoff_seconds,
        )
    raise ProviderConfigurationError(f"Unsupported provider: {settings.provider!r}")
