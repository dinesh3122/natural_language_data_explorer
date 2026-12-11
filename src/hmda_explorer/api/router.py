"""FastAPI application and routes for the HMDA query service."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from ..config import DEFAULT_DATABASE, load_provider_settings
from ..providers.contract import (
    ConversationMessage as ProviderConversationMessage,
    MAX_CONVERSATION_MESSAGE_CHARS,
    MAX_CONVERSATION_MESSAGES,
    ProviderConfigurationError,
    ProviderError,
    ProviderTimeoutError,
    ProviderTransportError,
    QueryPlanValidationError,
)
from ..providers.client import create_client
from ..query.executor import ExecutionError, ExecutionTimeoutError, ReadOnlyExecutor
from ..query.service import (
    QueryService,
    QueryServiceInputError,
    QueryServiceResponse,
)
from ..query.schema_retrieval import SchemaRetrievalError, create_schema_retriever
from ..schema import load_schema


class ConversationMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=MAX_CONVERSATION_MESSAGE_CHARS)


class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2_000)
    request_id: str | None = Field(default=None, min_length=1, max_length=128)
    field_selection: str | None = Field(default=None, min_length=1, max_length=128)
    conversation: list[ConversationMessage] = Field(
        default_factory=list,
        max_length=MAX_CONVERSATION_MESSAGES,
    )

    @field_validator("conversation")
    @classmethod
    def validate_conversation(
        cls, conversation: list[ConversationMessage]
    ) -> list[ConversationMessage]:
        if len(conversation) % 2:
            raise ValueError("conversation must contain complete exchanges")
        for index, message in enumerate(conversation):
            expected_role = "user" if index % 2 == 0 else "assistant"
            if message.role != expected_role:
                raise ValueError(
                    "conversation must alternate user and assistant messages"
                )
        return conversation


class QueryResponse(BaseModel):
    request_id: str
    question: str
    kind: Literal["query", "clarification", "refusal"]
    answer: str | None = None
    sql: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    clarification: str | None = None
    refusal_reason: str | None = None
    options: list[dict[str, str]] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    returned_row_count: int | None = None
    truncated: bool = False
    elapsed_ms: float | None = None


def _default_service() -> QueryService:
    settings = load_provider_settings()
    catalog = load_schema()
    return QueryService(
        provider=create_client(settings),
        catalog=catalog,
        executor=ReadOnlyExecutor(DEFAULT_DATABASE),
        schema_retriever=create_schema_retriever(catalog),
    )


def _response_model(response: QueryServiceResponse) -> QueryResponse:
    return QueryResponse(
        request_id=response.request_id,
        question=response.question,
        kind=response.kind,
        answer=response.answer,
        sql=response.sql,
        parameters=dict(response.parameters),
        assumptions=list(response.assumptions),
        clarification=response.clarification,
        refusal_reason=response.refusal_reason,
        options=[dict(option) for option in response.clarification_options],
        columns=list(response.columns),
        rows=[list(row) for row in response.rows],
        returned_row_count=response.returned_row_count,
        truncated=response.truncated,
        elapsed_ms=response.elapsed_ms,
    )


def _error_response(
    status_code: int,
    error_type: str,
    message: str,
    *,
    code: str | None = None,
    sql: str | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {"type": error_type, "message": message}
    if code:
        error["code"] = code
    if sql:
        error["sql"] = sql
    return JSONResponse(status_code=status_code, content={"error": error})


def create_app(service: QueryService | Any | None = None) -> FastAPI:
    """Create the API app, optionally with an injected query service for tests."""
    app = FastAPI(
        title="HMDA Natural-Language Data Explorer",
        version="0.1.0",
    )
    app.state.query_service = service

    def get_service() -> Any:
        if app.state.query_service is None:
            app.state.query_service = _default_service()
        return app.state.query_service

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return _error_response(422, "request_validation", "Request validation failed")

    @app.exception_handler(QueryServiceInputError)
    async def input_error_handler(
        request: Request, exc: QueryServiceInputError
    ) -> JSONResponse:
        return _error_response(400, "invalid_request", str(exc))

    @app.exception_handler(QueryPlanValidationError)
    async def plan_validation_handler(
        request: Request, exc: QueryPlanValidationError
    ) -> JSONResponse:
        return _error_response(
            422,
            "query_plan_validation",
            str(exc),
            code=getattr(exc, "code", None),
            sql=getattr(exc, "sql", None),
        )

    @app.exception_handler(ProviderConfigurationError)
    async def provider_configuration_handler(
        request: Request, exc: ProviderConfigurationError
    ) -> JSONResponse:
        return _error_response(503, "provider_configuration", str(exc))

    @app.exception_handler(SchemaRetrievalError)
    async def schema_retrieval_error_handler(
        request: Request, exc: SchemaRetrievalError
    ) -> JSONResponse:
        return _error_response(503, "schema_retrieval", str(exc))

    @app.exception_handler(ProviderTimeoutError)
    async def provider_timeout_handler(
        request: Request, exc: ProviderTimeoutError
    ) -> JSONResponse:
        return _error_response(504, "provider_timeout", "The model provider timed out")

    @app.exception_handler(ProviderTransportError)
    async def provider_transport_handler(
        request: Request, exc: ProviderTransportError
    ) -> JSONResponse:
        return _error_response(503, "provider_unavailable", "The model provider is unavailable")

    @app.exception_handler(ProviderError)
    async def provider_error_handler(
        request: Request, exc: ProviderError
    ) -> JSONResponse:
        return _error_response(503, "provider_error", "The model provider failed")

    @app.exception_handler(ExecutionTimeoutError)
    async def execution_timeout_handler(
        request: Request, exc: ExecutionTimeoutError
    ) -> JSONResponse:
        return _error_response(
            504,
            "execution_timeout",
            str(exc),
            sql=getattr(exc, "sql", None),
        )

    @app.exception_handler(ExecutionError)
    async def execution_error_handler(
        request: Request, exc: ExecutionError
    ) -> JSONResponse:
        return _error_response(
            422,
            "execution_error",
            str(exc),
            sql=getattr(exc, "sql", None),
        )

    @app.get("/health/live")
    def liveness() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def readiness() -> JSONResponse:
        try:
            report = get_service().readiness()
        except Exception:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "not_ready",
                    "checks": {
                        "application": {
                            "available": False,
                            "message": "Application dependencies could not be initialized",
                        }
                    },
                },
            )
        status_code = 200 if report.status == "ready" else 503
        return JSONResponse(
            status_code=status_code,
            content={"status": report.status, "checks": dict(report.checks)},
        )

    @app.post("/api/v1/query", response_model=QueryResponse)
    def query(request: QueryRequest) -> QueryResponse:
        response = get_service().run(
            request.question,
            request_id=request.request_id,
            field_selection=request.field_selection,
            conversation=tuple(
                ProviderConversationMessage(
                    role=message.role,
                    content=message.content,
                )
                for message in request.conversation
            ),
        )
        return _response_model(response)

    return app


app = create_app()
