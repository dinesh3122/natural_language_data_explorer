"""Synchronous orchestration for question-to-SQL-to-result requests."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence
from uuid import uuid4

from ..providers.contract import (
    AnswerRequest,
    ContractError,
    ConversationMessage,
    MAX_CONVERSATION_EXCHANGES,
    MAX_CONVERSATION_MESSAGES,
    LLMProvider,
    ProviderError,
    ProviderHealth,
    ProviderRequest,
)
from .query_plan import QueryKind, QueryPlan, Scalar
from .answer_formatter import AnswerFormatter
from .executor import ExecutionResult, ReadOnlyExecutor
from .guardrails import (
    GuardrailError,
    GuardrailPolicy,
    QuestionValidationError,
    validate_query_plan,
    validate_question,
)
from .preflight import PreflightChecker
from ..retrieval import (
    SchemaRetriever,
    create_schema_retriever,
)


MIN_QUERY_CONFIDENCE = 0.70


class QueryServiceInputError(ValueError):
    """Raised when a question or request ID is invalid."""


@dataclass(frozen=True)
class QueryServiceResponse:
    request_id: str
    question: str
    kind: QueryKind
    answer: str | None = None
    sql: str | None = None
    parameters: Mapping[str, Scalar] = field(default_factory=dict)
    assumptions: tuple[str, ...] = ()
    clarification: str | None = None
    clarification_options: tuple[Mapping[str, str], ...] = ()
    refusal_reason: str | None = None
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    returned_row_count: int | None = None
    truncated: bool = False
    elapsed_ms: float | None = None
    answer_source: Literal["llm", "formatter_fallback"] | None = None


@dataclass(frozen=True)
class ReadinessReport:
    status: Literal["ready", "not_ready"]
    checks: Mapping[str, Mapping[str, Any]]


class QueryService:
    """Coordinate provider generation, validation, execution, and formatting."""

    def __init__(
        self,
        *,
        provider: LLMProvider,
        catalog: Any,
        executor: ReadOnlyExecutor,
        guardrail_policy: GuardrailPolicy | None = None,
        answer_formatter: AnswerFormatter | None = None,
        preflight_checker: PreflightChecker | None = None,
        schema_retriever: SchemaRetriever | None = None,
        max_result_rows: int = 100,
        max_question_length: int = 2_000,
    ):
        if max_result_rows <= 0 or max_question_length <= 0:
            raise ValueError("Query service limits must be positive")
        self.provider = provider
        self.catalog = catalog
        self.executor = executor
        self.guardrail_policy = guardrail_policy or GuardrailPolicy.from_catalog(
            catalog,
            max_rows=max_result_rows,
        )
        self.answer_formatter = answer_formatter or AnswerFormatter()
        self.preflight_checker = preflight_checker or PreflightChecker(catalog)
        if schema_retriever is not None:
            self.schema_retriever = schema_retriever
        elif hasattr(catalog, "fields"):
            self.schema_retriever = create_schema_retriever(catalog)
        else:
            # Keep lightweight test/demonstration catalogs compatible with the
            # service; the production catalog always exposes the full manifest.
            self.schema_retriever = None
        self.max_result_rows = max_result_rows
        self.max_question_length = max_question_length

    def run(
        self,
        question: str,
        *,
        request_id: str | None = None,
        conversation: Sequence[ConversationMessage] = (),
        field_selection: str | None = None,
    ) -> QueryServiceResponse:
        question = self._validate_question(question)
        request_id = self._request_id(request_id)
        conversation = self._validate_conversation(conversation)
        preflight = self.preflight_checker.check(question)
        if preflight.decision == "refusal":
            return QueryServiceResponse(
                request_id=request_id,
                question=question,
                kind="refusal",
                answer=preflight.refusal_reason,
                refusal_reason=preflight.refusal_reason,
            )
        if field_selection is not None:
            field_selection = self._validate_field_selection(field_selection)
        retrieval = None
        retrieved_schema = None
        if self.schema_retriever is not None:
            retrieval = self.schema_retriever.retrieve(
                self._retrieval_question(question, conversation)
            )
            retrieved_schema = retrieval.schema
            if field_selection is not None:
                names = tuple(dict.fromkeys((field_selection, *retrieval.selected_fields)))
                retrieved_schema = self.schema_retriever.schema_for_fields(names)
        if field_selection is None and retrieval is not None and retrieval.decision == "clarification":
            return QueryServiceResponse(
                request_id=request_id,
                question=question,
                kind="clarification",
                answer=retrieval.clarification,
                clarification=retrieval.clarification,
                clarification_options=tuple(
                    {
                        "id": option.id,
                        "label": option.label,
                        "description": option.description,
                    }
                    for option in retrieval.clarification_options
                ),
            )
        provider_request = ProviderRequest.from_catalog(
            request_id=request_id,
            question=question,
            catalog=self.catalog,
            max_result_rows=self.max_result_rows,
            schema=retrieved_schema,
            conversation=conversation,
            selected_field=field_selection,
        )
        provider_result = self.provider.generate(provider_request)
        guardrail_repair_attempted = False
        while True:
            plan = provider_result.plan
            plan_response = self._non_query_plan_response(
                request_id=request_id,
                question=question,
                plan=plan,
                provider_request=provider_request,
                retrieval=retrieval,
            )
            if plan_response is not None:
                return plan_response

            try:
                validated = validate_query_plan(plan, self.guardrail_policy)
                break
            except GuardrailError as error:
                if guardrail_repair_attempted:
                    raise GuardrailError(error.code, error.message, sql=plan.sql) from error
                repaired_result = self.provider.repair_query_plan(
                    provider_request,
                    plan,
                    error_code=error.code,
                    error_message=error.message,
                )
                if repaired_result is None:
                    raise GuardrailError(error.code, error.message, sql=plan.sql) from error
                provider_result = repaired_result
                guardrail_repair_attempted = True

        execution = self.executor.execute(validated)
        return self._query_response(
            request_id=request_id,
            question=question,
            plan=plan,
            execution=execution,
        )

    def _non_query_plan_response(
        self,
        *,
        request_id: str,
        question: str,
        plan: QueryPlan,
        provider_request: ProviderRequest,
        retrieval,
    ) -> QueryServiceResponse | None:
        if plan.kind == "clarification":
            return QueryServiceResponse(
                request_id=request_id,
                question=question,
                kind=plan.kind,
                answer=plan.clarification,
                assumptions=plan.assumptions,
                clarification=plan.clarification,
                clarification_options=self._plan_options(plan, provider_request.schema),
            )
        if plan.kind == "refusal":
            return QueryServiceResponse(
                request_id=request_id,
                question=question,
                kind=plan.kind,
                answer=plan.refusal_reason,
                assumptions=plan.assumptions,
                refusal_reason=plan.refusal_reason,
            )
        if plan.confidence is None or plan.confidence > MIN_QUERY_CONFIDENCE:
            return None

        options = self._retrieval_options(retrieval)
        clarification = (
            "I am not more than 70% confident about the HMDA field or "
            "interpretation for this question."
        )
        if options:
            clarification += " Choose the closest interpretation below."
        else:
            clarification += " Please name the field or interpretation you want."
        return QueryServiceResponse(
            request_id=request_id,
            question=question,
            kind="clarification",
            answer=clarification,
            assumptions=plan.assumptions,
            clarification=clarification,
            clarification_options=options,
        )

    def readiness(self) -> ReadinessReport:
        checks: dict[str, dict[str, Any]] = {}
        database_available = False
        database_path = Path(self.executor.database_path)
        if not database_path.exists():
            checks["database"] = {
                "available": False,
                "message": "SQLite database file is missing",
            }
            checks["schema"] = {
                "available": False,
                "message": "Schema cannot be checked without the database",
            }
        else:
            try:
                connection = sqlite3.connect(
                    f"file:{database_path}?mode=ro",
                    uri=True,
                )
                try:
                    database_available = True
                    checks["database"] = {"available": True}
                    self.catalog.validate_database_schema(connection)
                    checks["schema"] = {"available": True}
                finally:
                    connection.close()
            except (sqlite3.Error, ValueError, KeyError) as exc:
                checks.setdefault(
                    "database",
                    {"available": database_available, "message": "SQLite is unavailable"},
                )
                checks["schema"] = {
                    "available": False,
                    "message": "SQLite schema does not match the application contract",
                }

        try:
            health: ProviderHealth = self.provider.health()
            checks["provider"] = {
                "available": health.available,
                "provider": health.provider,
                "model": health.model,
                "message": health.message,
            }
        except ProviderError:
            checks["provider"] = {
                "available": False,
                "message": "Configured provider is unavailable",
            }

        ready = all(check.get("available") is True for check in checks.values())
        return ReadinessReport(status="ready" if ready else "not_ready", checks=checks)

    def _validate_question(self, question: str) -> str:
        try:
            return validate_question(
                question,
                max_length=self.max_question_length,
            )
        except QuestionValidationError as error:
            raise QueryServiceInputError(error.message) from error

    def _validate_field_selection(self, field_selection: str) -> str:
        if not isinstance(field_selection, str) or not field_selection.strip():
            raise QueryServiceInputError(
                "field_selection must be a non-empty schema field name"
            )
        field_selection = field_selection.strip()
        available = {
            str(field.get("name")) for field in self.catalog.prompt_schema()
        }
        if field_selection not in available:
            raise QueryServiceInputError(
                "field_selection is not a valid clarification option"
            )
        return field_selection

    @staticmethod
    def _plan_options(plan, schema) -> tuple[Mapping[str, str], ...]:
        fields = {f["name"]: f for f in schema}
        options = []
        for choice in plan.choices:
            name, operation = choice["field"], choice["operation"]
            if name not in fields:
                continue
            field_label = name.replace("_", " ").replace("-", " ")
            if name.endswith("_numeric"):
                field_label = "reported " + field_label.removesuffix(" numeric")
            prefix = {"field": "Use", "count": "Count records using"}.get(operation, operation.capitalize())
            options.append({
                "id": name, "operation": operation, "label": f"{prefix} {field_label}",
                "description": str(fields[name].get("description", "")),
            })
        return tuple(options)

    @staticmethod
    def _retrieval_options(retrieval: Any) -> tuple[Mapping[str, str], ...]:
        if retrieval is None:
            return ()
        return tuple(
            {
                "id": option.id,
                "label": option.label,
                "description": option.description,
            }
            for option in getattr(retrieval, "clarification_options", ())
        )

    @staticmethod
    def _validate_conversation(
        conversation: Sequence[ConversationMessage],
    ) -> tuple[ConversationMessage, ...]:
        if not isinstance(conversation, Sequence):
            raise QueryServiceInputError("conversation must be a sequence")
        conversation = tuple(conversation)
        if len(conversation) > MAX_CONVERSATION_MESSAGES:
            raise QueryServiceInputError(
                "conversation cannot contain more than "
                f"{MAX_CONVERSATION_EXCHANGES} exchanges"
            )
        if len(conversation) % 2:
            raise QueryServiceInputError(
                "conversation must contain complete user/assistant exchanges"
            )
        if any(not isinstance(item, ConversationMessage) for item in conversation):
            raise QueryServiceInputError(
                "conversation contains an invalid message"
            )
        return conversation

    @staticmethod
    def _retrieval_question(
        question: str,
        conversation: Sequence[ConversationMessage],
    ) -> str:
        prior_questions = [
            message.content
            for message in conversation
            if message.role == "user"
        ]
        return "\n".join([question, *prior_questions])

    def _request_id(self, request_id: str | None) -> str:
        if request_id is None:
            return str(uuid4())
        if not isinstance(request_id, str) or not request_id.strip():
            raise QueryServiceInputError("request_id must be a non-empty string")
        return request_id.strip()

    def _query_response(
        self,
        *,
        request_id: str,
        question: str,
        plan: QueryPlan,
        execution: ExecutionResult,
    ) -> QueryServiceResponse:
        answer = None
        template = self.answer_formatter.prepare_template(execution, plan.parameters)
        if template is not None:
            try:
                answer_result = self.provider.generate_answer(
                    AnswerRequest(
                        request_id=request_id,
                        question=question,
                        result_layout=template.layout,
                        assumptions=tuple(plan.assumptions),
                        parameters=template.parameters,
                    )
                )
            except (ProviderError, ContractError, NotImplementedError):
                pass
            else:
                answer = template.render(answer_result.answer)
        answer_source = "llm" if answer is not None else "formatter_fallback"
        if answer is None:
            answer = self.answer_formatter.format(execution, assumptions=plan.assumptions)

        return QueryServiceResponse(
            request_id=request_id,
            question=question,
            kind="query",
            answer=answer,
            sql=plan.sql,
            parameters=dict(plan.parameters),
            assumptions=plan.assumptions,
            columns=execution.columns,
            rows=execution.rows,
            returned_row_count=execution.returned_row_count,
            truncated=execution.truncated,
            elapsed_ms=execution.elapsed_ms,
            answer_source=answer_source,
        )
