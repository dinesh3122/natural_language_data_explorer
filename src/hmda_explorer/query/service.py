"""Synchronous orchestration for question-to-SQL-to-result requests."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence
from uuid import uuid4

from ..providers.contract import (
    AnswerRequest,
    ConversationMessage,
    MAX_CONVERSATION_EXCHANGES,
    MAX_CONVERSATION_MESSAGES,
    LLMProvider,
    ProviderError,
    ProviderHealth,
    ProviderRequest,
)
from .query_plan import QueryKind, Scalar
from .answer_formatter import AnswerFormatter
from .executor import ExecutionResult, ReadOnlyExecutor
from .guardrails import GuardrailError, GuardrailPolicy, validate_query_plan
from .preflight import PreflightChecker
from .schema_retrieval import SchemaRetriever, create_schema_retriever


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
    refusal_reason: str | None = None
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    returned_row_count: int | None = None
    truncated: bool = False
    elapsed_ms: float | None = None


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
    ) -> QueryServiceResponse:
        question = self._validate_question(question)
        request_id = self._request_id(request_id)
        conversation = self._validate_conversation(conversation)
        preflight = self.preflight_checker.check(question)
        if preflight.decision == "clarification":
            return QueryServiceResponse(
                request_id=request_id,
                question=question,
                kind="clarification",
                answer=preflight.clarification,
                clarification=preflight.clarification,
            )
        retrieval = (
            self.schema_retriever.retrieve(
                self._retrieval_question(question, conversation)
            )
            if self.schema_retriever is not None
            else None
        )
        if retrieval is not None and retrieval.decision == "clarification":
            return QueryServiceResponse(
                request_id=request_id,
                question=question,
                kind="clarification",
                answer=retrieval.clarification,
                clarification=retrieval.clarification,
            )
        provider_request = ProviderRequest.from_catalog(
            request_id=request_id,
            question=question,
            catalog=self.catalog,
            max_result_rows=self.max_result_rows,
            schema=None if retrieval is None else retrieval.schema,
            conversation=conversation,
        )
        provider_result = self.provider.generate(provider_request)
        plan = provider_result.plan

        if plan.kind == "clarification":
            return QueryServiceResponse(
                request_id=request_id,
                question=question,
                kind=plan.kind,
                answer=plan.clarification,
                assumptions=plan.assumptions,
                clarification=plan.clarification,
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

        try:
            validated = validate_query_plan(plan, self.guardrail_policy)
        except GuardrailError as error:
            # The SQL is useful for debugging and user correction, but remains
            # explicitly marked as rejected and is never passed to the executor.
            raise GuardrailError(error.code, error.message, sql=plan.sql) from error
        execution = self.executor.execute(validated)
        return self._query_response(
            request_id=request_id,
            question=question,
            plan=plan,
            execution=execution,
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
        if not isinstance(question, str) or not question.strip():
            raise QueryServiceInputError("question must be a non-empty string")
        question = question.strip()
        if len(question) > self.max_question_length:
            raise QueryServiceInputError(
                f"question exceeds {self.max_question_length} characters"
            )
        return question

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
        plan: Any,
        execution: ExecutionResult,
    ) -> QueryServiceResponse:
        deterministic_answer = self.answer_formatter.format(
            execution,
            assumptions=plan.assumptions,
        )
        answer = deterministic_answer
        try:
            answer_result = self.provider.generate_answer(
                AnswerRequest(
                    request_id=request_id,
                    question=question,
                    formatted_result=deterministic_answer,
                    assumptions=tuple(plan.assumptions),
                )
            )
            answer = answer_result.answer
        except (ProviderError, NotImplementedError):
            # Answer synthesis improves readability but must never make a
            # verified query result unavailable. The deterministic summary is
            # the safe fallback for unavailable or unsupported answer models.
            answer = deterministic_answer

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
        )
