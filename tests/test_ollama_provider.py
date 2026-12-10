import json

import pytest

from hmda_explorer.config import ProviderSettings
from hmda_explorer.providers.contract import ProviderRequest, QueryPlanValidationError
from hmda_explorer.providers.ollama import (
    OllamaProvider,
    ProviderError,
    ProviderOutputError,
)
from hmda_explorer.schema import load_schema


def request() -> ProviderRequest:
    return ProviderRequest.from_catalog(
        request_id="req-ollama",
        question="How many applications were approved?",
        catalog=load_schema(),
    )


def provider() -> OllamaProvider:
    return OllamaProvider(
        ProviderSettings(
            model="llama3:latest",
            ollama_base_url="http://127.0.0.1:11434",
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
    assert "How many applications" in captured["payload"]["prompt"]


def test_ollama_generate_rejects_malformed_model_output(monkeypatch):
    instance = provider()
    monkeypatch.setattr(
        instance,
        "_request_json",
        lambda *args, **kwargs: {"response": "not-json"},
    )

    with pytest.raises(ProviderOutputError, match="valid JSON"):
        instance.generate(request())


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


def test_ollama_normalizes_common_llama_json_shape_drift(monkeypatch):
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

    result = instance.generate(request())
    assert result.plan.kind == "query"
    assert result.plan.sql == "SELECT 1"
    assert result.plan.parameters == {}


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


def test_ollama_health_handles_unavailable_service(monkeypatch):
    instance = provider()

    def unavailable(*args, **kwargs):
        raise ProviderError("connection failed")

    monkeypatch.setattr(instance, "_request_json", unavailable)
    health = instance.health()
    assert health.available is False
    assert health.message == "Ollama is unavailable"
