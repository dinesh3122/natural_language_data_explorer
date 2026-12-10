import pytest

from hmda_explorer.providers.contract import (
    ContractError,
    LLMProvider,
    ProviderHealth,
    ProviderTransportError,
    ProviderRequest,
    ProviderResult,
    ProviderConfigurationError,
    ProviderTimeoutError,
    QueryPlan,
    QueryPlanValidationError,
    RetryingProvider,
)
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


def test_provider_request_uses_only_the_curated_schema():
    provider_request = request()
    names = {field["name"] for field in provider_request.schema}
    assert provider_request.dialect == "sqlite"
    assert provider_request.response_format == "query_plan_v1"
    assert "combined_loan_to_value_ratio_numeric" in names
    assert "loan_to_value_ratio" not in names
    assert "_source_file_sha256" not in names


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


class FlakyProvider(FakeProvider):
    def __init__(self, failures: int, error_type=ProviderTransportError):
        self.failures = failures
        self.error_type = error_type
        self.calls = 0

    def generate(self, provider_request: ProviderRequest) -> ProviderResult:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error_type("temporary provider failure")
        return super().generate(provider_request)


def test_retrying_provider_retries_three_times_before_success():
    provider = FlakyProvider(failures=3)
    retrying = RetryingProvider(
        provider,
        max_retries=3,
        backoff_seconds=0,
        sleeper=lambda _: None,
    )

    result = retrying.generate(request())

    assert result.plan.kind == "query"
    assert provider.calls == 4


def test_retrying_provider_reraises_after_three_retries():
    provider = FlakyProvider(failures=10)
    retrying = RetryingProvider(
        provider,
        max_retries=3,
        backoff_seconds=0,
        sleeper=lambda _: None,
    )

    with pytest.raises(ProviderTransportError, match="temporary"):
        retrying.generate(request())
    assert provider.calls == 4


def test_retrying_provider_retries_timeouts():
    provider = FlakyProvider(failures=2, error_type=ProviderTimeoutError)
    retrying = RetryingProvider(
        provider,
        max_retries=3,
        backoff_seconds=0,
        sleeper=lambda _: None,
    )

    result = retrying.generate(request())

    assert result.plan.kind == "query"
    assert provider.calls == 3


def test_retrying_provider_does_not_retry_invalid_provider_output():
    provider = FlakyProvider(failures=0)
    calls = 0

    def invalid_output(_request):
        nonlocal calls
        calls += 1
        raise QueryPlanValidationError("invalid model output")

    provider.generate = invalid_output
    retrying = RetryingProvider(
        provider,
        max_retries=3,
        backoff_seconds=0,
        sleeper=lambda _: None,
    )

    with pytest.raises(QueryPlanValidationError, match="invalid model output"):
        retrying.generate(request())
    assert calls == 1
