from __future__ import annotations

import json
from io import BytesIO

import pytest

from hmda_explorer.config import ProviderSettings
from hmda_explorer.providers.contract import (
    AnswerRequest,
    ProviderConfigurationError,
    ProviderRequest,
    ProviderTimeoutError,
    QueryPlanValidationError,
)
from hmda_explorer.providers.client import OpenAIClient, OpenAIProvider
from hmda_explorer.query.query_plan import validate_query_plan_json
from hmda_explorer.schema import load_schema


def request() -> ProviderRequest:
    catalog = load_schema()
    return ProviderRequest.from_catalog(
        request_id="req-openai",
        question="What percentage of applicants are Hispanic?",
        catalog=catalog,
        schema=tuple(catalog.prompt_schema()[:6]),
    )


def answer_request() -> AnswerRequest:
    return AnswerRequest(
        request_id="req-answer",
        question="What is the average loan amount by county?",
        formatted_result=(
            "The query returned 2 rows. Preview: county name=Los Angeles County, "
            "average loan amount=603,374.27."
        ),
        assumptions=("Each application row counts once.",),
    )


def provider(*, repair_attempts: int = 0) -> OpenAIClient:
    return OpenAIClient(
        ProviderSettings(
            provider="openai",
            model="gpt-6.1-sol",
            openai_api_key="test-key",
            repair_attempts=repair_attempts,
        )
    )


def plan_json(kind="query") -> str:
    return json.dumps(
        {
            "kind": kind,
            "sql": (
                "SELECT COUNT(*) FROM v_hmda_applications "
                "WHERE derived_ethnicity = :ethnicity"
                if kind == "query"
                else None
            ),
            "parameters": {"ethnicity": "Hispanic or Latino"} if kind == "query" else {},
            "assumptions": [],
            "confidence": 0.95 if kind == "query" else None,
            "clarification": "Which county should be used?" if kind == "clarification" else None,
            "refusal_reason": "The request is unsupported." if kind == "refusal" else None,
        }
    )


def test_openai_generate_uses_structured_chat_completion(monkeypatch):
    instance = provider()
    captured = {}

    def fake_request(method, path, payload=None):
        captured.update(method=method, path=path, payload=payload)
        return {
            "choices": [{"message": {"content": plan_json()}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
        }

    monkeypatch.setattr(instance, "_request_json", fake_request)
    result = instance.generate(request())

    assert result.plan.kind == "query"
    assert result.plan.parameters == {"ethnicity": "Hispanic or Latino"}
    assert captured["method"] == "POST"
    assert captured["path"] == "/chat/completions"
    assert captured["payload"]["model"] == "gpt-6.1-sol"
    assert captured["payload"]["response_format"]["type"] == "json_schema"
    assert captured["payload"]["response_format"]["json_schema"]["strict"] is False
    assert captured["payload"]["reasoning_effort"] == "medium"
    assert captured["payload"]["store"] is False
    assert result.usage["total_tokens"] == 20


def test_openai_refusal_becomes_non_executable_refusal_plan(monkeypatch):
    instance = provider()
    monkeypatch.setattr(
        instance,
        "_request_json",
        lambda *args, **kwargs: {
            "choices": [{"message": {"refusal": "I cannot answer that safely."}}]
        },
    )

    result = instance.generate(request())

    assert result.plan.kind == "refusal"
    assert result.plan.sql is None
    assert result.plan.refusal_reason == "I cannot answer that safely."


def test_openai_generate_answer_uses_plain_text_completion(monkeypatch):
    instance = provider()
    captured = {}

    def fake_request(method, path, payload=None):
        captured.update(method=method, path=path, payload=payload)
        return {
            "choices": [
                {
                    "message": {
                        "content": (
                            "Los Angeles County had an average loan amount of "
                            "$603,374.27."
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 40, "completion_tokens": 12},
        }

    monkeypatch.setattr(instance, "_request_json", fake_request)
    result = instance.generate_answer(answer_request())

    assert result.answer == (
        "Los Angeles County had an average loan amount of $603,374.27."
    )
    assert captured["method"] == "POST"
    assert captured["path"] == "/chat/completions"
    assert captured["payload"]["model"] == "gpt-6.1-sol"
    assert "response_format" not in captured["payload"]
    assert "What is the average loan amount by county?" in captured["payload"]["messages"][0]["content"]
    assert "603,374.27" in captured["payload"]["messages"][0]["content"]


def test_openai_invalid_output_is_query_plan_validation_error(monkeypatch):
    instance = provider()
    monkeypatch.setattr(
        instance,
        "_request_json",
        lambda *args, **kwargs: {
            "choices": [{"message": {"content": "not-json"}}]
        },
    )

    with pytest.raises(QueryPlanValidationError, match="valid JSON"):
        instance.generate(request())


def test_openai_can_make_one_bounded_repair_attempt(monkeypatch):
    instance = provider(repair_attempts=1)
    calls = []

    def fake_request(method, path, payload=None):
        calls.append(payload)
        if len(calls) == 1:
            return {"choices": [{"message": {"content": "not-json"}}]}
        return {"choices": [{"message": {"content": plan_json("clarification")}}]}

    monkeypatch.setattr(instance, "_request_json", fake_request)
    result = instance.generate(request())

    assert result.plan.kind == "clarification"
    assert len(calls) == 2
    assert calls[0]["response_format"]["type"] == "json_schema"
    assert calls[1]["response_format"]["type"] == "json_schema"


def test_openai_requires_api_key():
    with pytest.raises(ProviderConfigurationError, match="OPENAI_API_KEY"):
        OpenAIProvider(ProviderSettings(provider="openai"))


def test_compatible_endpoint_keeps_model_namespace_and_splits_chat_roles(monkeypatch):
    instance = OpenAIClient(ProviderSettings(
        provider="openai", model="qwen/test-model", openai_base_url="https://example.test/v1",
    ))
    calls = []

    def reply(req, timeout):
        assert not req.has_header("Authorization")
        calls.append(req)
        if len(calls) == 1:
            payload = {"data": [{"id": "qwen/test-model"}]}
        else:
            content = plan_json() if len(calls) == 2 else "A grounded answer."
            payload = {"choices": [{"message": {"content": content}}]}
        return BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr("hmda_explorer.providers.client.urlopen", reply)
    assert instance.health().available
    assert calls[0].full_url.endswith("/models")
    assert instance.generate(request()).plan.kind == "query"
    assert instance.generate_answer(answer_request()).answer == "A grounded answer."
    choices_schema = json.loads(calls[1].data)["response_format"]["json_schema"]["schema"]["properties"]["choices"]
    assert "uniqueItems" not in choices_schema
    duplicate = {"field": "county_name", "operation": "count"}
    with pytest.raises(QueryPlanValidationError, match="non-unique"):
        validate_query_plan_json({**json.loads(plan_json("clarification")), "choices": [duplicate, duplicate]})
    for call, question in zip(calls[1:], [request().question, answer_request().question]):
        messages = json.loads(call.data)["messages"]
        assert [m["role"] for m in messages] == ["system", "user"]
        assert question in messages[1]["content"]


def test_openai_closes_response_when_request_times_out(monkeypatch):
    instance = provider()

    class TimeoutResponse:
        def __init__(self):
            self.closed = False

        def read(self):
            raise TimeoutError("request timed out")

        def close(self):
            self.closed = True

    response = TimeoutResponse()
    monkeypatch.setattr(
        "hmda_explorer.providers.client.urlopen",
        lambda *args, **kwargs: response,
    )

    with pytest.raises(ProviderTimeoutError):
        instance._request_json("POST", "/chat/completions", {"x": 1})

    assert response.closed is True
