"""Stable provider request, result, error, and interface contracts.

Provider implementation details live in `client.py` and provider-specific
adapters under `providers/`. Query-plan validation and prompt construction live
with the rest of the query pipeline under `query/`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal, Mapping, Sequence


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


class AnswerGenerationError(ProviderError):
    """Raised when a provider cannot produce a usable natural-language answer."""


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{name} must be a non-empty string")
    return value.strip()


ConversationRole = Literal["user", "assistant"]
MAX_CONVERSATION_EXCHANGES = 5
MAX_CONVERSATION_MESSAGES = MAX_CONVERSATION_EXCHANGES * 2
MAX_CONVERSATION_MESSAGE_CHARS = 2_000


@dataclass(frozen=True)
class ConversationMessage:
    """Natural-language UI context supplied to a provider request."""

    role: ConversationRole
    content: str

    def __post_init__(self) -> None:
        if self.role not in {"user", "assistant"}:
            raise ContractError("Conversation messages must be user or assistant role")
        _require_text(self.content, "conversation content")
        if len(self.content) > MAX_CONVERSATION_MESSAGE_CHARS:
            raise ContractError(
                "Conversation messages must not exceed "
                f"{MAX_CONVERSATION_MESSAGE_CHARS} characters"
            )


@dataclass(frozen=True)
class ProviderRequest:
    """Provider input containing only the curated schema contract."""

    request_id: str
    question: str
    schema_version: str
    schema: tuple[Mapping[str, Any], ...]
    conversation: tuple[ConversationMessage, ...] = ()
    dialect: str = "sqlite"
    response_format: str = "query_plan_v1"
    max_result_rows: int = 100
    dataset_scope: str = ""
    selected_field: str | None = None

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
        if len(self.conversation) > MAX_CONVERSATION_MESSAGES:
            raise ContractError(
                "Provider requests support at most "
                f"{MAX_CONVERSATION_EXCHANGES} conversation exchanges"
            )
        if len(self.conversation) % 2:
            raise ContractError("Conversation context must contain complete exchanges")
        for index, message in enumerate(self.conversation):
            if not isinstance(message, ConversationMessage):
                raise ContractError(
                    f"Conversation message {index} must be ConversationMessage"
                )
            expected_role = "user" if index % 2 == 0 else "assistant"
            if message.role != expected_role:
                raise ContractError(
                    "Conversation context must alternate user and assistant messages"
                )

    @classmethod
    def from_catalog(
        cls,
        request_id: str,
        question: str,
        catalog: Any,
        *,
        max_result_rows: int = 100,
        schema: Sequence[Mapping[str, Any]] | None = None,
        conversation: Sequence[ConversationMessage] = (),
        selected_field: str | None = None,
    ) -> "ProviderRequest":
        scope = catalog.manifest["scope"]
        counties = ", ".join(county["name"] for county in scope["counties"])
        return cls(
            request_id=request_id,
            question=question,
            schema=tuple(catalog.prompt_schema() if schema is None else schema),
            conversation=tuple(conversation),
            selected_field=selected_field,
            schema_version=str(catalog.manifest["manifest_version"]),
            max_result_rows=max_result_rows,
            dataset_scope=f"Activity year {scope['activity_year']}. Covered counties: {counties}.",
        )


@dataclass(frozen=True)
class AnswerRequest:
    """Provider input for a natural-language template with result placeholders."""

    request_id: str
    question: str
    result_layout: str
    assumptions: tuple[str, ...] = ()
    parameters: tuple[Mapping[str, Any], ...] = ()
    response_format: str = "answer_template_v1"

    def __post_init__(self) -> None:
        _require_text(self.request_id, "request_id")
        _require_text(self.question, "question")
        _require_text(self.result_layout, "result_layout")
        if self.response_format != "answer_template_v1":
            raise ContractError("Unsupported answer response format")
        if any(not isinstance(item, str) or not item.strip() for item in self.assumptions):
            raise ContractError("Answer assumptions must be non-empty strings")


@dataclass(frozen=True)
class ProviderAnswerResult:
    """The provider's answer template, before the app inserts any values."""

    request_id: str
    provider: str
    model: str
    answer: str
    latency_ms: float | None = None
    usage: Mapping[str, int] = field(default_factory=dict)
    raw_output: str | None = None
    expected_request_id: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.request_id, "request_id")
        _require_text(self.provider, "provider")
        _require_text(self.model, "model")
        _require_text(self.answer, "answer")
        if (
            self.expected_request_id is not None
            and self.request_id != self.expected_request_id
        ):
            raise ContractError("Provider answer request_id does not match the request")
        if self.latency_ms is not None and self.latency_ms < 0:
            raise ContractError("latency_ms cannot be negative")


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
    plan: "QueryPlan"
    latency_ms: float | None = None
    usage: Mapping[str, int] = field(default_factory=dict)
    raw_output: str | None = None
    expected_request_id: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.request_id, "request_id")
        _require_text(self.provider, "provider")
        _require_text(self.model, "model")
        if (
            self.expected_request_id is not None
            and self.request_id != self.expected_request_id
        ):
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

    def repair_query_plan(
        self,
        provider_request: ProviderRequest,
        invalid_plan: "QueryPlan",
        *,
        error_code: str,
        error_message: str,
    ) -> ProviderResult | None:
        """Correct one guardrail-rejected plan when the adapter enables repair."""
        return None

    def generate_answer(self, answer_request: AnswerRequest) -> ProviderAnswerResult:
        """Turn verified query results into a grounded natural-language answer."""
        raise AnswerGenerationError(
            f"Provider {self.provider_name!r} does not support answer synthesis"
        )

    @abstractmethod
    def health(self) -> ProviderHealth:
        """Return availability without making a query-generation request."""
        raise NotImplementedError
