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
    QUERY_PLAN_JSON_SCHEMA,
    QueryPlan,
    QueryPlanValidationError,
    ProviderTimeoutError,
    ProviderTransportError,
    validate_query_plan_json,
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
        response = None
        try:
            response = urlopen(request, timeout=self.settings.timeout_seconds)
            body = response.read().decode("utf-8")
        except HTTPError as exc:
            if exc.code == 429 or exc.code >= 500:
                raise ProviderTransportError("Ollama request failed transiently") from exc
            raise ProviderError("Ollama request was rejected") from exc
        except TimeoutError as exc:
            raise ProviderTimeoutError("Ollama request timed out") from exc
        except (URLError, OSError) as exc:
            raise ProviderTransportError("Ollama request failed at the transport layer") from exc
        finally:
            # Closing the response socket aborts an in-flight Ollama generation
            # when the client-side timeout fires instead of leaving the server
            # request running after the API has returned an error.
            if response is not None:
                response.close()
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
- For clarification, set kind to clarification, sql to null, parameters to {{}},
  and refusal_reason to null; never combine clarification text with kind query.
- Return refusal when the question cannot be answered safely from this dataset.
- Do not execute SQL and do not claim that results have been verified.

Request ID: {provider_request.request_id}
Question: {provider_request.question}
Dialect: {provider_request.dialect}
Maximum result rows: {provider_request.max_result_rows}
Schema version: {provider_request.schema_version}
Curated schema JSON: {schema}
"""

    def _generate_response(self, prompt: str) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/api/generate",
            {
                "model": self.settings.model,
                "prompt": prompt,
                "stream": False,
                "format": QUERY_PLAN_JSON_SCHEMA,
                "options": {"temperature": self.settings.temperature},
            },
        )

    @staticmethod
    def _parse_plan_response(response: Mapping[str, Any]) -> tuple[QueryPlan, str]:
        raw_output = response.get("response")
        if not isinstance(raw_output, str) or not raw_output.strip():
            raise QueryPlanValidationError(
                "Ollama response did not contain model output"
            )
        try:
            output = json.loads(raw_output)
        except json.JSONDecodeError as exc:
            raise QueryPlanValidationError(
                "Ollama model output was not valid JSON"
            ) from exc
        validate_query_plan_json(output)
        try:
            return QueryPlan.from_mapping(output), raw_output
        except QueryPlanValidationError:
            # Some models recognize ambiguity but leave kind="query" and SQL in
            # the object. Convert that specific response to a non-executable
            # clarification rather than surfacing a confusing contract error or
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

    @staticmethod
    def _repair_prompt(
        provider_request: ProviderRequest,
        raw_output: str,
        validation_error: QueryPlanValidationError,
    ) -> str:
        bounded_output = raw_output[:4000]
        return f"""Repair the following invalid query-plan JSON. Return only one JSON object matching the required schema from the original request. Do not explain the repair.

Validation error: {validation_error}
Invalid output:
{bounded_output}

Original question: {provider_request.question}
Request ID: {provider_request.request_id}
"""

    @staticmethod
    def _usage(response: Mapping[str, Any]) -> dict[str, int]:
        return {
            key: value
            for key, value in response.items()
            if key in {"prompt_eval_count", "eval_count"} and isinstance(value, int)
        }

    def generate(self, provider_request: ProviderRequest) -> ProviderResult:
        started = time.perf_counter()
        response = self._generate_response(self._prompt(provider_request))
        try:
            plan, raw_output = self._parse_plan_response(response)
        except QueryPlanValidationError as validation_error:
            if self.settings.repair_attempts != 1:
                raise
            raw_output = response.get("response")
            if not isinstance(raw_output, str):
                raise
            repair_response = self._generate_response(
                self._repair_prompt(provider_request, raw_output, validation_error)
            )
            plan, raw_output = self._parse_plan_response(repair_response)
            response = repair_response

        usage = self._usage(response)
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
