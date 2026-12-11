"""Provider clients, transport, retries, and provider selection.

The provider boundary intentionally has one implementation module. Query-plan
and prompt semantics live in :mod:`hmda_explorer.query`; this module owns the
network-facing behavior and keeps transient retries close to the HTTP client.
"""

from __future__ import annotations

import json
import socket
import time
from copy import deepcopy
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from ..config import ProviderSettings
from ..query.prompts import (
    ANSWER_SYSTEM_INSTRUCTIONS,
    QUERY_PLAN_SYSTEM_INSTRUCTIONS,
    build_answer_prompt,
    build_query_plan_guardrail_repair_prompt,
    build_query_plan_prompt,
    build_query_plan_repair_prompt,
)
from ..query.query_plan import (
    QUERY_PLAN_JSON_SCHEMA,
    QueryPlan,
    parse_query_plan_output,
)
from .contract import (
    AnswerGenerationError,
    AnswerRequest,
    LLMProvider,
    ProviderAnswerResult,
    ProviderConfigurationError,
    ProviderError,
    ProviderHealth,
    ProviderRequest,
    ProviderResult,
    ProviderTimeoutError,
    ProviderTransportError,
    QueryPlanValidationError,
)


class ProviderClient(LLMProvider):
    """Concrete provider client with inline transient retry behavior."""

    def __init__(self, settings: ProviderSettings, *, expected_provider: str | None = None):
        if expected_provider is not None and settings.provider != expected_provider:
            raise ProviderConfigurationError(
                f"{type(self).__name__} requires provider={expected_provider!r}, "
                f"got {settings.provider!r}"
            )
        if settings.provider not in {"openai", "ollama"}:
            raise ProviderConfigurationError(
                f"Unsupported provider: {settings.provider!r}"
            )
        self._native_openai = urlsplit(settings.openai_base_url).hostname == "api.openai.com"
        self._plan_schema = QUERY_PLAN_JSON_SCHEMA
        if settings.provider == "openai" and not self._native_openai:
            # XGrammar cannot compile uniqueItems. Completed plans still undergo full local validation.
            self._plan_schema = deepcopy(QUERY_PLAN_JSON_SCHEMA)
            del self._plan_schema["properties"]["choices"]["uniqueItems"]
        if settings.provider == "openai" and self._native_openai and not settings.openai_api_key.strip():
            raise ProviderConfigurationError(
                "OPENAI_API_KEY is required when HMDA_PROVIDER=openai"
            )
        self.settings = settings
        self.provider_name = settings.provider
        self.model_name = settings.model

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self.provider_name == "openai":
            base_url = self.settings.openai_base_url
            key = self.settings.openai_api_key.strip()
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            configuration_statuses = frozenset({400, 401, 403, 404})
            provider_label = "OpenAI"
        else:
            base_url = self.settings.ollama_base_url
            headers = {}
            configuration_statuses = frozenset()
            provider_label = "Ollama"

        url = f"{base_url.rstrip('/')}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request_headers = {
            "Content-Type": "application/json",
            "User-Agent": "hmda-natural-language-data-explorer/0.1.0",
        }
        request_headers.update(headers)
        request = Request(
            url,
            data=data,
            headers=request_headers,
            method=method,
        )
        response = None
        try:
            response = urlopen(request, timeout=self.settings.timeout_seconds)
            body = response.read().decode("utf-8")
        except HTTPError as exc:
            if exc.code == 429 or exc.code >= 500:
                raise ProviderTransportError(
                    f"{provider_label} request failed transiently"
                ) from exc
            if exc.code in configuration_statuses:
                raise ProviderConfigurationError(
                    f"{provider_label} rejected the configured model or request"
                ) from exc
            raise ProviderError(f"{provider_label} request was rejected") from exc
        except (TimeoutError, socket.timeout) as exc:
            raise ProviderTimeoutError(f"{provider_label} request timed out") from exc
        except (URLError, OSError) as exc:
            raise ProviderTransportError(
                f"{provider_label} request failed at the transport layer"
            ) from exc
        finally:
            if response is not None:
                response.close()

        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise QueryPlanValidationError(
                f"{provider_label} returned invalid JSON"
            ) from exc
        if not isinstance(parsed, dict):
            raise QueryPlanValidationError(
                f"{provider_label} returned a non-object JSON response"
            )
        return parsed

    def _retry(self, operation: Callable[[], Any]) -> Any:
        for attempt in range(self.settings.max_retries + 1):
            try:
                return operation()
            except (ProviderTransportError, ProviderTimeoutError):
                if attempt >= self.settings.max_retries:
                    raise
                time.sleep(self.settings.retry_backoff_seconds * (2**attempt))
        raise AssertionError("retry loop exited without a provider result")

    def _ensure_prompt_budget(self, prompt: str) -> None:
        if len(prompt) > self.settings.max_prompt_chars:
            raise ProviderConfigurationError(
                "The provider prompt exceeds HMDA_PROVIDER_MAX_PROMPT_CHARS; "
                "reduce the retrieved schema context"
            )

    def _chat_messages(self, prompt: str, instructions: str) -> list[dict[str, str]]:
        if self._native_openai:
            return [{"role": "system", "content": prompt}]
        # Compatible chat templates such as Qwen require a user turn.
        if prompt.startswith(instructions):
            return [
                {"role": "system", "content": instructions},
                {"role": "user", "content": prompt[len(instructions):].lstrip("\n")},
            ]
        # The bounded JSON repair prompt is a standalone request.
        return [{"role": "user", "content": prompt}]

    def _generate_plan_once(
        self, provider_request: ProviderRequest, prompt: str
    ) -> dict[str, Any]:
        del provider_request
        if self.provider_name == "openai":
            return self._request_json(
                "POST",
                "/chat/completions",
                {
                    "model": self.settings.model,
                    "messages": self._chat_messages(prompt, QUERY_PLAN_SYSTEM_INSTRUCTIONS),
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "query_plan_v1",
                            "description": "A read-only SQLite query plan.",
                            # Dynamic parameter keys are validated locally.
                            "strict": False,
                            "schema": self._plan_schema,
                        },
                    },
                    "reasoning_effort": self.settings.reasoning_effort,
                    "max_completion_tokens": self.settings.max_output_tokens,
                    "store": False,
                },
            )
        return self._request_json(
            "POST",
            "/api/generate",
            {
                "model": self.settings.model,
                "prompt": prompt,
                "stream": False,
                "format": QUERY_PLAN_JSON_SCHEMA,
                "options": {
                    "temperature": self.settings.temperature,
                    "num_ctx": self.settings.context_tokens,
                    "num_predict": self.settings.max_output_tokens,
                },
            },
        )

    def _generate_answer_once(
        self, answer_request: AnswerRequest, prompt: str
    ) -> dict[str, Any]:
        del answer_request
        if self.provider_name == "openai":
            return self._request_json(
                "POST",
                "/chat/completions",
                {
                    "model": self.settings.model,
                    "messages": self._chat_messages(prompt, ANSWER_SYSTEM_INSTRUCTIONS),
                    "reasoning_effort": self.settings.reasoning_effort,
                    "max_completion_tokens": self.settings.max_output_tokens,
                    "store": False,
                },
            )
        return self._request_json(
            "POST",
            "/api/generate",
            {
                "model": self.settings.model,
                "prompt": prompt,
                "stream": False,
                "options": {
                    "temperature": self.settings.temperature,
                    "num_ctx": self.settings.context_tokens,
                    "num_predict": self.settings.max_output_tokens,
                },
            },
        )

    def _plan_raw_output(self, response: Mapping[str, Any]) -> str | None:
        if self.provider_name == "ollama":
            raw_output = response.get("response")
            return raw_output if isinstance(raw_output, str) else None

        choices = response.get("choices")
        if not isinstance(choices, list) or not choices:
            raise QueryPlanValidationError("OpenAI response did not contain choices")
        choice = choices[0]
        if not isinstance(choice, Mapping):
            raise QueryPlanValidationError("OpenAI response contained an invalid choice")
        message = choice.get("message")
        if not isinstance(message, Mapping):
            raise QueryPlanValidationError("OpenAI response did not contain a message")
        refusal = message.get("refusal")
        if isinstance(refusal, str) and refusal.strip():
            return json.dumps(
                {
                    "kind": "refusal",
                    "sql": None,
                    "parameters": {},
                    "assumptions": [],
                    "confidence": None,
                    "clarification": None,
                    "refusal_reason": refusal.strip(),
                }
            )
        content = message.get("content")
        return content if isinstance(content, str) else None

    def _answer_raw_output(self, response: Mapping[str, Any]) -> str | None:
        if self.provider_name == "ollama":
            raw_output = response.get("response")
            return raw_output if isinstance(raw_output, str) else None
        choices = response.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        choice = choices[0]
        if not isinstance(choice, Mapping):
            return None
        message = choice.get("message")
        if not isinstance(message, Mapping):
            return None
        content = message.get("content")
        return content if isinstance(content, str) else None

    @staticmethod
    def _usage(response: Mapping[str, Any]) -> dict[str, int]:
        keys = {
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "prompt_eval_count",
            "eval_count",
        }
        usage = response.get("usage")
        source = usage if isinstance(usage, Mapping) else response
        return {
            key: int(value)
            for key, value in source.items()
            if key in keys and isinstance(value, int)
        }

    def generate(self, provider_request: ProviderRequest) -> ProviderResult:
        started = time.perf_counter()
        prompt = build_query_plan_prompt(provider_request)
        self._ensure_prompt_budget(prompt)
        response = self._retry(
            lambda: self._generate_plan_once(provider_request, prompt)
        )
        try:
            plan, raw_output = parse_query_plan_output(
                self._plan_raw_output(response), provider_name=self.provider_name
            )
        except QueryPlanValidationError as validation_error:
            if self.settings.repair_attempts != 1:
                raise
            raw_output = self._plan_raw_output(response)
            if raw_output is None:
                raise
            repair_prompt = build_query_plan_repair_prompt(
                provider_request, raw_output, validation_error
            )
            self._ensure_prompt_budget(repair_prompt)
            response = self._retry(
                lambda: self._generate_plan_once(provider_request, repair_prompt)
            )
            plan, raw_output = parse_query_plan_output(
                self._plan_raw_output(response), provider_name=self.provider_name
            )

        return ProviderResult(
            request_id=provider_request.request_id,
            provider=self.provider_name,
            model=self.model_name,
            plan=plan,
            latency_ms=(time.perf_counter() - started) * 1000,
            usage=self._usage(response),
            raw_output=raw_output,
            expected_request_id=provider_request.request_id,
        )

    def repair_query_plan(
        self,
        provider_request: ProviderRequest,
        invalid_plan: QueryPlan,
        *,
        error_code: str,
        error_message: str,
    ) -> ProviderResult | None:
        if self.settings.guardrail_repair_attempts != 1:
            return None
        started = time.perf_counter()
        prompt = build_query_plan_guardrail_repair_prompt(
            provider_request,
            invalid_plan,
            error_code=error_code,
            error_message=error_message,
        )
        self._ensure_prompt_budget(prompt)
        response = self._retry(
            lambda: self._generate_plan_once(provider_request, prompt)
        )
        plan, raw_output = parse_query_plan_output(
            self._plan_raw_output(response), provider_name=self.provider_name
        )
        return ProviderResult(
            request_id=provider_request.request_id,
            provider=self.provider_name,
            model=self.model_name,
            plan=plan,
            latency_ms=(time.perf_counter() - started) * 1000,
            usage=self._usage(response),
            raw_output=raw_output,
            expected_request_id=provider_request.request_id,
        )

    def generate_answer(self, answer_request: AnswerRequest) -> ProviderAnswerResult:
        started = time.perf_counter()
        prompt = build_answer_prompt(answer_request)
        self._ensure_prompt_budget(prompt)
        response = self._retry(
            lambda: self._generate_answer_once(answer_request, prompt)
        )
        raw_output = self._answer_raw_output(response)
        if not isinstance(raw_output, str) or not raw_output.strip():
            raise AnswerGenerationError(
                f"{self.provider_name} returned an empty answer"
            )
        return ProviderAnswerResult(
            request_id=answer_request.request_id,
            provider=self.provider_name,
            model=self.model_name,
            answer=raw_output.strip(),
            latency_ms=(time.perf_counter() - started) * 1000,
            usage=self._usage(response),
            raw_output=raw_output,
            expected_request_id=answer_request.request_id,
        )

    def health(self) -> ProviderHealth:
        try:
            if self.provider_name == "openai":
                response = self._request_json("GET", "/models")
                models = response.get("data", [])
                model_names = {
                    model.get("id")
                    for model in models
                    if isinstance(model, dict) and isinstance(model.get("id"), str)
                }
                if self.model_name not in model_names:
                    return ProviderHealth(
                        provider=self.provider_name,
                        model=self.model_name,
                        available=False,
                        message=(
                            "OpenAI-compatible provider is reachable but the "
                            "configured model is unavailable"
                        ),
                    )
                message = "OpenAI-compatible provider is reachable and the configured model is available"
            else:
                response = self._request_json("GET", "/api/tags")
                models = response.get("models", [])
                model_names = {
                    model.get("name")
                    for model in models
                    if isinstance(model, dict) and isinstance(model.get("name"), str)
                }
                if model_names and self.model_name not in model_names:
                    return ProviderHealth(
                        provider=self.provider_name,
                        model=self.model_name,
                        available=False,
                        message="Ollama is reachable but the configured model is unavailable",
                    )
                message = "Ollama is reachable"
            return ProviderHealth(
                provider=self.provider_name,
                model=self.model_name,
                available=True,
                message=message,
            )
        except ProviderError:
            label = "OpenAI" if self.provider_name == "openai" else "Ollama"
            return ProviderHealth(
                provider=self.provider_name,
                model=self.model_name,
                available=False,
                message=f"{label} is unavailable",
            )


class OpenAIClient(ProviderClient):
    """OpenAI provider client."""

    def __init__(self, settings: ProviderSettings):
        super().__init__(settings, expected_provider="openai")


class OllamaClient(ProviderClient):
    """Ollama provider client."""

    def __init__(self, settings: ProviderSettings):
        super().__init__(settings, expected_provider="ollama")


def create_client(settings: ProviderSettings | None = None) -> ProviderClient:
    """Create the configured client; model changes remain configuration-only."""
    if settings is None:
        from ..config import load_provider_settings

        settings = load_provider_settings()
    if not isinstance(settings, ProviderSettings):
        raise ProviderConfigurationError("create_client requires ProviderSettings")
    if settings.provider == "openai":
        return OpenAIClient(settings)
    if settings.provider == "ollama":
        return OllamaClient(settings)
    raise ProviderConfigurationError(f"Unsupported provider: {settings.provider!r}")


# Compatibility names for callers that still use the earlier terminology.
OpenAIProvider = OpenAIClient
OllamaProvider = OllamaClient
create_provider = create_client
