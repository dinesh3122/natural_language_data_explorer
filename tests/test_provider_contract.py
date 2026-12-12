import json

import pytest

from hmda_explorer.config import ProviderSettings
from hmda_explorer.providers.client import OpenAIClient
from hmda_explorer.providers.contract import (
    AnswerRequest,
    ConversationMessage,
    ContractError,
    LLMProvider,
    ProviderHealth,
    ProviderTransportError,
    ProviderRequest,
    ProviderResult,
    ProviderConfigurationError,
    ProviderTimeoutError,
    QueryPlanValidationError,
)
from hmda_explorer.query.query_plan import QueryPlan, parse_query_plan_output
from hmda_explorer.schema import load_schema


def request() -> ProviderRequest:
    return ProviderRequest.from_catalog(
        request_id="req-123",
        question="What is the average loan amount by loan type?",
        catalog=load_schema(),
    )


def test_query_plan_round_trips_a_safe_structured_query():
    plan = QueryPlan.from_mapping(
        {
            "kind": "query",
            "sql": "SELECT loan_type_label, AVG(loan_amount_numeric) FROM v_hmda_applications GROUP BY loan_type_label",
            "parameters": {},
            "assumptions": ["Excluded rows without a numeric loan amount."],
        }
    )

    assert plan.kind == "query"
    assert plan.sql.startswith("SELECT")
    assert plan.to_mapping()["assumptions"] == [
        "Excluded rows without a numeric loan amount."
    ]


@pytest.mark.parametrize(
    "mapping",
    [
        {"kind": "query", "sql": "", "parameters": {}},
        {"kind": "query", "sql": "SELECT 1", "parameters": {"x": object()}},
        {"kind": "clarification", "sql": "SELECT 1", "clarification": "Clarify."},
        {"kind": "refusal", "refusal_reason": "Unsupported", "parameters": {"x": 1}},
        {"kind": "unknown", "refusal_reason": "Unsupported"},
    ],
)
def test_query_plan_rejects_invalid_shapes(mapping):
    with pytest.raises(QueryPlanValidationError):
        QueryPlan.from_mapping(mapping)


def test_query_plan_supports_clarification_and_refusal_without_sql():
    clarification = QueryPlan.from_mapping(
        {"kind": "clarification", "clarification": "Which county?"}
    )
    refusal = QueryPlan.from_mapping(
        {"kind": "refusal", "refusal_reason": "The field is not available."}
    )
    assert clarification.sql is None
    assert refusal.sql is None


def test_clarification_choice_round_trip_and_invalid_operation():
    message = QueryPlan(kind="clarification", clarification="Which calculation?", confidence=None,
                        choices=({"field": "interest_rate_numeric", "operation": "median"},)).to_mapping()
    plan, _ = parse_query_plan_output(json.dumps(message), provider_name="openai")
    assert plan.choices == ({"field": "interest_rate_numeric", "operation": "median"},)
    message["choices"] = [{"field": "interest_rate_numeric", "operation": "unknown"}]
    with pytest.raises(QueryPlanValidationError):
        parse_query_plan_output(json.dumps(message), provider_name="openai")


@pytest.mark.parametrize("confidence", [-0.01, 1.01, True, "high"])
def test_query_plan_rejects_invalid_confidence(confidence):
    with pytest.raises(QueryPlanValidationError, match="confidence"):
        QueryPlan(
            kind="query",
            sql="SELECT 1",
            confidence=confidence,
        )


def test_provider_request_uses_only_the_curated_schema():
    provider_request = request()
    names = {field["name"] for field in provider_request.schema}
    assert provider_request.dialect == "sqlite"
    assert provider_request.response_format == "query_plan_v1"
    assert "combined_loan_to_value_ratio_numeric" in names
    assert "loan_to_value_ratio" not in names
    assert "_source_file_sha256" not in names


def test_provider_request_carries_only_bounded_complete_conversation_context():
    provider_request = ProviderRequest.from_catalog(
        request_id="req-context",
        question="What about Santa Barbara?",
        catalog=load_schema(),
        conversation=(
            ConversationMessage(
                role="user",
                content="How many applications were approved?",
            ),
            ConversationMessage(
                role="assistant",
                content="There were 12 applications.",
            ),
        ),
    )

    assert provider_request.conversation[0].role == "user"
    assert provider_request.conversation[1].content == "There were 12 applications."

    with pytest.raises(ContractError, match="complete exchanges"):
        ProviderRequest.from_catalog(
            request_id="req-incomplete",
            question="Follow up",
            catalog=load_schema(),
            conversation=(
                ConversationMessage(role="user", content="Prior question"),
            ),
        )


class FakeProvider(LLMProvider):
    provider_name = "fake"
    model_name = "fake-model"

    def generate(self, provider_request: ProviderRequest) -> ProviderResult:
        return ProviderResult(
            request_id=provider_request.request_id,
            provider=self.provider_name,
            model=self.model_name,
            plan=QueryPlan.from_mapping(
                {"kind": "query", "sql": "SELECT 1", "parameters": {}}
            ),
        )

    def health(self) -> ProviderHealth:
        return ProviderHealth(
            provider=self.provider_name,
            model=self.model_name,
            available=True,
            message="fake provider ready",
        )


def test_provider_contract_returns_request_bound_result_and_health():
    provider = FakeProvider()
    result = provider.generate(request())
    health = provider.health()
    assert result.request_id == "req-123"
    assert result.plan.kind == "query"
    assert health.available is True


def test_provider_result_rejects_mismatched_request_id():
    with pytest.raises(ContractError):
        ProviderResult(
            request_id="different",
            provider="fake",
            model="fake-model",
            plan=QueryPlan.from_mapping(
                {"kind": "query", "sql": "SELECT 1", "parameters": {}}
            ),
            expected_request_id="req-123",
        )


def answer_request() -> AnswerRequest:
    return AnswerRequest(
        request_id="req-answer",
        question="What is the average loan amount by county?",
        result_layout="application_count = {{r1c1}} (number)",
    )


def test_provider_client_retries_transport_failures_inline(monkeypatch):
    provider = OpenAIClient(
        ProviderSettings(
            provider="openai", openai_api_key="test-key", max_prompt_chars=100_000
        )
    )
    calls = 0

    def flaky_generate(_request, _prompt):
        nonlocal calls
        calls += 1
        if calls <= 3:
            raise ProviderTransportError("temporary provider failure")
        return {
            "choices": [{"message": {"content": json.dumps({
                "kind": "query",
                "sql": "SELECT 1",
                "parameters": {},
                "assumptions": [],
                "confidence": 0.95,
                "clarification": None,
                "refusal_reason": None,
            })}}]
        }

    monkeypatch.setattr(provider, "_generate_plan_once", flaky_generate)
    monkeypatch.setattr("hmda_explorer.providers.client.time.sleep", lambda _: None)

    result = provider.generate(request())

    assert result.plan.kind == "query"
    assert calls == 4


def test_provider_client_retries_answer_timeouts_inline(monkeypatch):
    provider = OpenAIClient(
        ProviderSettings(
            provider="openai", openai_api_key="test-key", max_prompt_chars=100_000
        )
    )
    calls = 0

    def flaky_answer(_request, _prompt):
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise ProviderTimeoutError("temporary answer timeout")
        return {
            "choices": [{"message": {"content": "There were {{r1c1}} applications."}}]
        }

    monkeypatch.setattr(provider, "_generate_answer_once", flaky_answer)
    monkeypatch.setattr("hmda_explorer.providers.client.time.sleep", lambda _: None)

    result = provider.generate_answer(answer_request())

    assert result.answer == "There were {{r1c1}} applications."
    assert calls == 3


def test_provider_client_does_not_retry_invalid_provider_output(monkeypatch):
    provider = OpenAIClient(
        ProviderSettings(
            provider="openai", openai_api_key="test-key", max_prompt_chars=100_000
        )
    )
    calls = 0

    def invalid_output(_request, _prompt):
        nonlocal calls
        calls += 1
        return {"choices": [{"message": {"content": "not-json"}}]}

    monkeypatch.setattr(provider, "_generate_plan_once", invalid_output)

    with pytest.raises(QueryPlanValidationError, match="valid JSON"):
        provider.generate(request())
    assert calls == 1
