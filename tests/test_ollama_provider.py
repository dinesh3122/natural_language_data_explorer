import json

import pytest

from hmda_explorer.config import ProviderSettings
from hmda_explorer.providers.contract import (
    AnswerRequest,
    ProviderConfigurationError,
    ProviderRequest,
    ProviderTimeoutError,
    QueryPlanValidationError,
)
from hmda_explorer.query.query_plan import QUERY_PLAN_JSON_SCHEMA
from hmda_explorer.providers.client import OllamaClient, OllamaProvider
from hmda_explorer.providers.contract import ProviderError
from hmda_explorer.schema import load_schema


def request() -> ProviderRequest:
    catalog = load_schema()
    return ProviderRequest.from_catalog(
        request_id="req-ollama",
        question="How many applications were approved?",
        catalog=catalog,
        schema=tuple(catalog.prompt_schema()[:4]),
    )


def answer_request() -> AnswerRequest:
    return AnswerRequest(
        request_id="req-answer",
        question="What is the average loan amount by county?",
        formatted_result=(
            "The query returned 2 rows. Preview: county name=Los Angeles County, "
            "average loan amount=603,374.27."
        ),
    )


def provider(*, repair_attempts: int = 0) -> OllamaClient:
    return OllamaClient(
        ProviderSettings(
            provider="ollama",
            model="llama3:latest",
            ollama_base_url="http://127.0.0.1:11434",
            repair_attempts=repair_attempts,
        )
    )


def test_ollama_generate_maps_json_output_to_query_plan(monkeypatch):
    instance = provider()
    captured = {}

    def fake_request(method, path, payload=None):
        captured.update(method=method, path=path, payload=payload)
        return {
            "response": json.dumps(
                {
                    "kind": "query",
                    "sql": "SELECT COUNT(*) AS application_count FROM v_hmda_applications",
                    "parameters": {},
                    "assumptions": [],
                    "confidence": 0.95,
                    "clarification": None,
                    "refusal_reason": None,
                }
            ),
            "prompt_eval_count": 10,
            "eval_count": 8,
        }

    monkeypatch.setattr(instance, "_request_json", fake_request)
    result = instance.generate(request())

    assert result.request_id == "req-ollama"
    assert result.model == "llama3:latest"
    assert result.plan.kind == "query"
    assert result.usage == {"prompt_eval_count": 10, "eval_count": 8}
    assert captured["method"] == "POST"
    assert captured["path"] == "/api/generate"
    assert captured["payload"]["model"] == "llama3:latest"
    assert captured["payload"]["format"] == QUERY_PLAN_JSON_SCHEMA
    assert captured["payload"]["options"]["num_ctx"] == 16384
    assert captured["payload"]["options"]["num_predict"] == 1024
    assert "How many applications" in captured["payload"]["prompt"]


def test_ollama_generate_answer_uses_plain_text_generation(monkeypatch):
    instance = provider()
    captured = {}

    def fake_request(method, path, payload=None):
        captured.update(method=method, path=path, payload=payload)
        return {
            "response": "Los Angeles County had the higher average loan amount.",
            "eval_count": 12,
        }

    monkeypatch.setattr(instance, "_request_json", fake_request)
    result = instance.generate_answer(answer_request())

    assert result.answer == "Los Angeles County had the higher average loan amount."
    assert captured["path"] == "/api/generate"
    assert "format" not in captured["payload"]
    assert "What is the average loan amount by county?" in captured["payload"]["prompt"]
    assert "603,374.27" in captured["payload"]["prompt"]


def test_ollama_rejects_prompts_over_the_configured_budget():
    instance = OllamaProvider(
        ProviderSettings(
            provider="ollama",
            model="llama3:latest",
            max_prompt_chars=100,
        )
    )

    with pytest.raises(ProviderConfigurationError, match="prompt exceeds"):
        instance.generate(request())


def test_ollama_generate_rejects_malformed_model_output(monkeypatch):
    instance = provider()
    monkeypatch.setattr(
        instance,
        "_request_json",
        lambda *args, **kwargs: {"response": "not-json"},
    )

    with pytest.raises(QueryPlanValidationError, match="valid JSON"):
        instance.generate(request())


def test_ollama_converts_contradictory_query_with_clarification_to_clarification(
    monkeypatch,
):
    instance = provider()
    monkeypatch.setattr(
        instance,
        "_request_json",
        lambda *args, **kwargs: {
            "response": json.dumps(
                {
                    "kind": "query",
                    "sql": "SELECT COUNT(*) FROM v_hmda_applications LIMIT 1",
                    "parameters": {},
                    "assumptions": [],
                    "confidence": 0.40,
                    "clarification": (
                        "Which HMDA field's exempt status should be counted?"
                    ),
                    "refusal_reason": None,
                }
            )
        },
    )

    result = instance.generate(request())

    assert result.plan.kind == "clarification"
    assert result.plan.sql is None
    assert result.plan.parameters == {}
    assert result.plan.clarification == (
        "Which HMDA field's exempt status should be counted?"
    )


def test_ollama_generate_surfaces_query_plan_validation_errors(monkeypatch):
    instance = provider()
    monkeypatch.setattr(
        instance,
        "_request_json",
        lambda *args, **kwargs: {
            "response": json.dumps(
                {
                    "kind": "query",
                    "sql": "SELECT 1",
                    "parameters": [],
                    "assumptions": [],
                    "unexpected": "field",
                }
            )
        },
    )

    with pytest.raises(QueryPlanValidationError):
        instance.generate(request())


def test_ollama_rejects_json_shape_drift(monkeypatch):
    instance = provider()
    monkeypatch.setattr(
        instance,
        "_request_json",
        lambda *args, **kwargs: {
            "response": json.dumps(
                {
                    "query": "SELECT 1",
                    "parameters": [],
                    "assumptions": [],
                    "clarification": [],
                    "refusal_reason": [],
                }
            )
        },
    )

    with pytest.raises(QueryPlanValidationError, match="schema validation"):
        instance.generate(request())


def test_ollama_can_make_one_bounded_repair_attempt_when_enabled(monkeypatch):
    instance = provider(repair_attempts=1)
    calls = []

    def fake_request(method, path, payload=None):
        calls.append(payload)
        if len(calls) == 1:
            return {"response": "not-json"}
        return {
            "response": json.dumps(
                {
                    "kind": "clarification",
                    "sql": None,
                    "parameters": {},
                    "assumptions": [],
                    "confidence": None,
                    "clarification": "Which county should be used?",
                    "refusal_reason": None,
                }
            )
        }

    monkeypatch.setattr(instance, "_request_json", fake_request)
    result = instance.generate(request())

    assert result.plan.kind == "clarification"
    assert len(calls) == 2
    assert calls[0]["format"] == QUERY_PLAN_JSON_SCHEMA
    assert calls[1]["format"] == QUERY_PLAN_JSON_SCHEMA


def test_ollama_health_reports_reachable_model(monkeypatch):
    instance = provider()
    monkeypatch.setattr(
        instance,
        "_request_json",
        lambda *args, **kwargs: {"models": [{"name": "llama3:latest"}]},
    )

    health = instance.health()
    assert health.available is True
    assert health.model == "llama3:latest"


def test_ollama_closes_response_when_generation_times_out(monkeypatch):
    instance = provider()

    class TimeoutResponse:
        def __init__(self):
            self.closed = False

        def read(self):
            raise TimeoutError("generation timed out")

        def close(self):
            self.closed = True

    response = TimeoutResponse()
    monkeypatch.setattr(
        "hmda_explorer.providers.client.urlopen",
        lambda *args, **kwargs: response,
    )

    with pytest.raises(ProviderTimeoutError):
        instance._request_json("POST", "/api/generate", {"prompt": "cancel me"})

    assert response.closed is True


def test_ollama_health_handles_unavailable_service(monkeypatch):
    instance = provider()

    def unavailable(*args, **kwargs):
        raise ProviderError("connection failed")

    monkeypatch.setattr(instance, "_request_json", unavailable)
    health = instance.health()
    assert health.available is False
    assert health.message == "Ollama is unavailable"
