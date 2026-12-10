"""Ollama implementation of the provider contract."""

from __future__ import annotations

import json
import time
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..config import ProviderSettings
from .contract import (
    LLMProvider,
    ProviderError,
    ProviderHealth,
    ProviderConfigurationError,
    ProviderRequest,
    ProviderResult,
    QueryPlan,
    QueryPlanValidationError,
    ProviderTimeoutError,
    ProviderTransportError,
)


class OllamaProvider(LLMProvider):
    """Generate structured query plans through Ollama's local HTTP API."""

    provider_name = "ollama"

    def __init__(self, settings: ProviderSettings):
        if settings.provider != self.provider_name:
            raise ProviderConfigurationError(
                f"OllamaProvider requires provider='ollama', got {settings.provider!r}"
            )
        self.settings = settings
        self.model_name = settings.model

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.settings.ollama_base_url}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method=method,
        )
        try:
            with urlopen(request, timeout=self.settings.timeout_seconds) as response:
                body = response.read().decode("utf-8")
        except HTTPError as exc:
            if exc.code == 429 or exc.code >= 500:
                raise ProviderTransportError("Ollama request failed transiently") from exc
            raise ProviderError("Ollama request was rejected") from exc
        except TimeoutError as exc:
            raise ProviderTimeoutError("Ollama request timed out") from exc
        except (URLError, OSError) as exc:
            raise ProviderTransportError("Ollama request failed at the transport layer") from exc
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise QueryPlanValidationError("Ollama returned invalid JSON") from exc
        if not isinstance(parsed, dict):
            raise QueryPlanValidationError("Ollama returned a non-object JSON response")
        return parsed

    @staticmethod
    def _prompt(provider_request: ProviderRequest) -> str:
        schema = json.dumps(
            list(provider_request.schema), ensure_ascii=False, separators=(",", ":")
        )
        return f"""You are a read-only SQLite query planner for the HMDA natural-language data explorer.

Return exactly one JSON object and no markdown. The object must match this shape:
{{
  "kind": "query" | "clarification" | "refusal",
  "sql": "SELECT ..." | null,
  "parameters": {{}},
  "assumptions": [],
  "clarification": "..." | null,
  "refusal_reason": "..." | null
}}

Rules:
- Use only SQLite SQL and the curated v_hmda_applications view.
- Generate read-only SELECT statements only; never generate writes, DDL, or multiple statements.
- Use named parameters for user-provided values instead of interpolating them.
- Use the supplied schema names and metadata; do not invent columns.
- Return clarification when the question is ambiguous or needs an interpretation.
- Return refusal when the question cannot be answered safely from this dataset.
- Do not execute SQL and do not claim that results have been verified.

Request ID: {provider_request.request_id}
Question: {provider_request.question}
Dialect: {provider_request.dialect}
Maximum result rows: {provider_request.max_result_rows}
Schema version: {provider_request.schema_version}
Curated schema JSON: {schema}
"""

    @staticmethod
    def _normalize_output(output: Any) -> dict[str, Any]:
        """Normalize harmless JSON-shape drift before strict contract validation."""
        if not isinstance(output, dict):
            raise QueryPlanValidationError("Ollama model output was not a JSON object")
        normalized = dict(output)

        # Llama-family prompts sometimes use ``query`` for the SQL string.
        if "sql" not in normalized and isinstance(normalized.get("query"), str):
            normalized["sql"] = normalized.pop("query")
        if "kind" not in normalized and isinstance(normalized.get("sql"), str):
            normalized["kind"] = "query"

        # Some models emit empty arrays for optional scalar fields or for an
        # empty named-parameter object. Empty values have an unambiguous mapping.
        if normalized.get("parameters") == []:
            normalized["parameters"] = {}
        for name in ("clarification", "refusal_reason"):
            if normalized.get(name) == []:
                normalized[name] = None
        return normalized

    def generate(self, provider_request: ProviderRequest) -> ProviderResult:
        started = time.perf_counter()
        response = self._request_json(
            "POST",
            "/api/generate",
            {
                "model": self.settings.model,
                "prompt": self._prompt(provider_request),
                "stream": False,
                "format": "json",
                "options": {"temperature": self.settings.temperature},
            },
        )
        raw_output = response.get("response")
        if not isinstance(raw_output, str) or not raw_output.strip():
            raise QueryPlanValidationError("Ollama response did not contain model output")
        try:
            output = json.loads(raw_output)
        except json.JSONDecodeError as exc:
            raise QueryPlanValidationError(
                "Ollama model output was not valid JSON"
            ) from exc
        plan = QueryPlan.from_mapping(self._normalize_output(output))

        usage = {
            key: value
            for key, value in response.items()
            if key in {"prompt_eval_count", "eval_count"} and isinstance(value, int)
        }
        return ProviderResult(
            request_id=provider_request.request_id,
            provider=self.provider_name,
            model=self.model_name,
            plan=plan,
            latency_ms=(time.perf_counter() - started) * 1000,
            usage=usage,
            raw_output=raw_output,
            expected_request_id=provider_request.request_id,
        )

    def health(self) -> ProviderHealth:
        try:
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
            return ProviderHealth(
                provider=self.provider_name,
                model=self.model_name,
                available=True,
                message="Ollama is reachable",
            )
        except ProviderError:
            return ProviderHealth(
                provider=self.provider_name,
                model=self.model_name,
                available=False,
                message="Ollama is unavailable",
            )
