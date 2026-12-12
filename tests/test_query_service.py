import json
import sqlite3

import pytest

from hmda_explorer.providers.contract import (
    AnswerRequest,
    ConversationMessage,
    LLMProvider,
    ProviderHealth,
    ProviderAnswerResult,
    ProviderRequest,
    ProviderResult,
    QueryPlanValidationError,
)
from hmda_explorer.query.executor import ReadOnlyExecutor
from hmda_explorer.query.guardrails import GuardrailError, GuardrailPolicy
from hmda_explorer.query.query_plan import QueryPlan
from hmda_explorer.query.service import (
    QueryService,
    QueryServiceInputError,
)
from hmda_explorer.retrieval import (
    ClarificationOption,
    RetrievalResult,
    SchemaRetriever,
)
from hmda_explorer.schema import load_schema


class StubProvider(LLMProvider):
    provider_name = "stub"
    model_name = "test-model"

    def __init__(self, plan):
        self.plan = plan
        self.requests: list[ProviderRequest] = []

    def generate(self, provider_request):
        self.requests.append(provider_request)
        return ProviderResult(
            request_id=provider_request.request_id,
            provider=self.provider_name,
            model=self.model_name,
            plan=self.plan,
        )

    def health(self):
        return ProviderHealth(
            provider=self.provider_name,
            model=self.model_name,
            available=True,
            message="stub ready",
        )


class SynthesizingStubProvider(StubProvider):
    def __init__(self, plan, answer_template):
        super().__init__(plan)
        self.answer_requests: list[AnswerRequest] = []
        self.answer_template = answer_template

    def generate_answer(self, answer_request: AnswerRequest):
        self.answer_requests.append(answer_request)
        return ProviderAnswerResult(
            request_id=answer_request.request_id,
            provider=self.provider_name,
            model=self.model_name,
            answer=self.answer_template,
            expected_request_id=answer_request.request_id,
        )


class FakeCatalog:
    manifest = {
        "manifest_version": "test",
        "scope": {
            "activity_year": 2024,
            "counties": [
                {"fips": "06037", "name": "Los Angeles County"},
                {"fips": "06083", "name": "Santa Barbara County"},
            ],
        },
        "companion_scope": {
            "range_fields": {},
            "value_status_fields": [],
        },
    }
    queryable_columns = ("row_id", "county_name", "amount")

    def prompt_schema(self):
        return [
            {"name": name, "description": name, "semantic_type": "test"}
            for name in self.queryable_columns
        ]

    def validate_database_schema(self, connection):
        names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            )
        }
        if "v_hmda_applications" not in names:
            raise ValueError("fixture is missing the application view")


class SelectionRetriever:
    def __init__(self):
        self.selected = None

    def retrieve(self, question):
        return RetrievalResult(
            decision="clarification",
            schema=(),
            clarification="Which field should I use?",
            selected_fields=("amount",),
        )

    def schema_for_fields(self, field_names):
        self.selected = tuple(field_names)
        return ({"name": field_names[0], "description": "selected"},)


def database(tmp_path):
    path = tmp_path / "fixture.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE v_hmda_applications "
            "(row_id INTEGER, county_name TEXT, amount REAL)"
        )
        connection.executemany(
            "INSERT INTO v_hmda_applications VALUES (?, ?, ?)",
            [(1, "Los Angeles County", 100.0), (2, "Santa Barbara County", 200.0)],
        )
    return path


def make_service(tmp_path, plan):
    provider = StubProvider(plan)
    service = QueryService(
        provider=provider,
        catalog=FakeCatalog(),
        executor=ReadOnlyExecutor(database(tmp_path)),
        guardrail_policy=GuardrailPolicy(
            allowed_columns=frozenset(FakeCatalog.queryable_columns)
        ),
    )
    return service, provider


def test_query_service_executes_plan_and_formats_result(tmp_path):
    service, provider = make_service(
        tmp_path,
        QueryPlan(
            kind="query",
            sql=(
                "SELECT county_name, SUM(amount) AS total "
                "FROM v_hmda_applications GROUP BY county_name LIMIT 10"
            ),
        ),
    )

    response = service.run("What is the total amount by county?", request_id="req-1")

    assert response.kind == "query"
    assert response.request_id == "req-1"
    assert response.columns == ("county_name", "total")
    assert response.returned_row_count == 2
    assert response.sql is not None
    assert response.answer.startswith("The query returned 2 rows.")
    assert provider.requests[0].request_id == "req-1"


def test_query_service_renders_template_using_verified_result_and_parameters(tmp_path):
    provider = SynthesizingStubProvider(
        QueryPlan(
            kind="query",
            sql=(
                "SELECT county_name, AVG(amount) AS average_amount "
                "FROM v_hmda_applications WHERE amount >= :cutoff "
                "GROUP BY county_name ORDER BY county_name LIMIT 10"
            ),
            parameters={"cutoff": 90},
            assumptions=("Each application row counts once.",),
        ),
        "For amounts of at least ${{p1}}, the averages were "
        "${{r1c2}} in {{r1c1}} and ${{r2c2}} in {{r2c1}}.",
    )
    service = QueryService(
        provider=provider,
        catalog=FakeCatalog(),
        executor=ReadOnlyExecutor(database(tmp_path)),
        guardrail_policy=GuardrailPolicy(
            allowed_columns=frozenset(FakeCatalog.queryable_columns)
        ),
    )

    response = service.run(
        "What is the average loan amount by county?", request_id="req-answer"
    )

    assert response.answer == (
        "For amounts of at least $90, the averages were "
        "$100 in Los Angeles County and $200 in Santa Barbara County."
    )
    assert response.answer_source == "llm"
    assert len(provider.answer_requests) == 1
    answer_request = provider.answer_requests[0]
    assert answer_request.request_id == "req-answer"
    assert answer_request.question == "What is the average loan amount by county?"
    assert answer_request.result_layout.splitlines() == [
        "county_name = {{r1c1}} (text) | average_amount = {{r1c2}} (number)",
        "county_name = {{r2c1}} (text) | average_amount = {{r2c2}} (number)",
    ]
    assert answer_request.parameters == ({"name": "cutoff", "value": 90, "slot": "{{p1}}"},)
    assert answer_request.assumptions == ("Each application row counts once.",)


def test_query_service_falls_back_when_template_contains_an_invented_count(tmp_path):
    plan = QueryPlan(
        kind="query",
        sql="SELECT COUNT(*) AS application_count FROM v_hmda_applications LIMIT 10",
    )
    provider = SynthesizingStubProvider(plan, "There were 700 applications and {{r1c1}} loans.")
    service = QueryService(
        provider=provider,
        catalog=FakeCatalog(),
        executor=ReadOnlyExecutor(database(tmp_path)),
    )

    response = service.run("How many applications were reported?")

    assert len(provider.answer_requests) == 1
    assert response.answer == "There were 2 applications."
    assert response.answer_source == "formatter_fallback"


def test_query_service_forwards_conversation_context_to_provider(tmp_path):
    service, provider = make_service(
        tmp_path,
        QueryPlan(
            kind="query",
            sql="SELECT COUNT(*) AS application_count FROM v_hmda_applications LIMIT 10",
        ),
    )

    service.run(
        "What about Santa Barbara?",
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

    assert [
        (message.role, message.content)
        for message in provider.requests[0].conversation
    ] == [
        ("user", "How many applications were approved?"),
        ("assistant", "There were 12 applications."),
    ]


def test_query_service_uses_prior_user_questions_for_schema_retrieval(tmp_path):
    catalog = load_schema()
    provider = StubProvider(
        QueryPlan(
            kind="query",
            sql="SELECT COUNT(*) AS application_count FROM v_hmda_applications LIMIT 10",
        )
    )

    class RecordingRetriever:
        def __init__(self):
            self.questions = []

        def retrieve(self, question):
            self.questions.append(question)
            return RetrievalResult(
                decision="proceed",
                schema=tuple(catalog.prompt_schema()[:4]),
            )

    retriever = RecordingRetriever()
    service = QueryService(
        provider=provider,
        catalog=catalog,
        executor=ReadOnlyExecutor(database(tmp_path)),
        schema_retriever=retriever,
    )

    service.run(
        "What about Santa Barbara?",
        conversation=(
            ConversationMessage(
                role="user",
                content="What was the average loan amount?",
            ),
            ConversationMessage(
                role="assistant",
                content="The average was $400,000.",
            ),
        ),
    )

    assert retriever.questions == [
        "What about Santa Barbara?\nWhat was the average loan amount?"
    ]


def test_query_service_sends_retrieved_schema_context_to_provider(tmp_path):
    provider = StubProvider(
        QueryPlan(
            kind="query",
            sql="SELECT COUNT(*) AS application_count FROM v_hmda_applications LIMIT 10",
        )
    )
    catalog = load_schema()
    service = QueryService(
        provider=provider,
        catalog=catalog,
        executor=ReadOnlyExecutor(database(tmp_path)),
    )

    response = service.run("What is the average loan amount by county?")

    assert response.kind == "query"
    schema = provider.requests[0].schema
    names = {field["name"] for field in schema}
    assert "loan_amount_numeric" in names
    assert len(json.dumps(schema, separators=(",", ":"))) <= 12_000
    assert len(schema) < len(catalog.prompt_schema())


def test_query_service_uses_structured_field_selection_to_resume_query(tmp_path):
    provider = StubProvider(
        QueryPlan(
            kind="query",
            sql="SELECT COUNT(*) AS application_count FROM v_hmda_applications LIMIT 10",
        )
    )
    retriever = SelectionRetriever()
    service = QueryService(
        provider=provider,
        catalog=FakeCatalog(),
        executor=ReadOnlyExecutor(database(tmp_path)),
        schema_retriever=retriever,
    )

    response = service.run(
        "How many applications had a numeric amount above 100?",
        field_selection="amount",
    )

    assert response.kind == "query"
    assert retriever.selected == ("amount",)
    assert provider.requests[0].selected_field == "amount"
    assert provider.requests[0].schema == (
        {"name": "amount", "description": "selected"},
    )


def test_clarification_choices_carry_operations_and_only_offer_supplied_fields(tmp_path):
    service, _ = make_service(tmp_path, QueryPlan(
        kind="clarification", clarification="Which measure should I use?",
        choices=({"field": "amount", "operation": "mean"},
                 {"field": "amount", "operation": "median"},
                 {"field": "unavailable", "operation": "sum"}),
    ))
    response = service.run("Compare the amounts on my report.")
    assert [(o["id"], o["label"]) for o in response.clarification_options] == [
        ("amount", "Mean amount"), ("amount", "Median amount"),
    ]


def test_button_turn_keeps_selected_measure_and_original_filter_context(tmp_path):
    service, provider = make_service(tmp_path, QueryPlan(kind="clarification", clarification="Which cutoff?"))
    catalog = load_schema()
    service.catalog = catalog
    service.schema_retriever = SchemaRetriever(catalog)
    history = (ConversationMessage("user", "Compare costs for manufactured homes by county."),
               ConversationMessage("assistant", "Which cost measure do you mean?"))
    service.run("Mean reported total loan costs", field_selection="total_loan_costs_numeric",
                conversation=history)
    request = provider.requests[0]
    assert request.question == "Mean reported total loan costs" and request.conversation == history
    assert request.selected_field == "total_loan_costs_numeric"
    assert {"total_loan_costs_numeric", "county_name", "construction_method_label"} <= {
        field["name"] for field in request.schema
    }


@pytest.mark.parametrize("confidence", [0.69, 0.70])
def test_query_service_returns_field_choices_at_or_below_confidence_threshold(
    tmp_path, confidence
):
    provider = StubProvider(
        QueryPlan(
            kind="query",
            sql="SELECT COUNT(*) FROM v_hmda_applications LIMIT 10",
            confidence=confidence,
        )
    )

    class Retriever:
        def retrieve(self, question):
            return RetrievalResult(
                decision="proceed",
                schema=tuple(FakeCatalog().prompt_schema()),
                selected_fields=("amount",),
                clarification_options=(
                    ClarificationOption(
                        id="amount",
                        label="Amount",
                        description="Application amount.",
                    ),
                ),
            )

    service = QueryService(
        provider=provider,
        catalog=FakeCatalog(),
        executor=ReadOnlyExecutor(database(tmp_path)),
        guardrail_policy=GuardrailPolicy(
            allowed_columns=frozenset(FakeCatalog.queryable_columns)
        ),
        schema_retriever=Retriever(),
    )

    response = service.run("How many applications had an amount?")

    assert response.kind == "clarification"
    assert response.sql is None
    assert response.clarification_options == (
        {
            "id": "amount",
            "label": "Amount",
            "description": "Application amount.",
        },
    )


def test_query_service_returns_bound_parameters(tmp_path):
    service, _ = make_service(
        tmp_path,
        QueryPlan(
            kind="query",
            sql=(
                "SELECT county_name FROM v_hmda_applications "
                "WHERE county_name = :county LIMIT 10"
            ),
            parameters={"county": "Los Angeles County"},
        ),
    )

    response = service.run("Show Los Angeles applications")

    assert response.parameters == {"county": "Los Angeles County"}
    assert response.rows == (("Los Angeles County",),)


def test_query_service_preflight_returns_refusal_without_calling_provider(
    tmp_path,
):
    service, provider = make_service(
        tmp_path,
        QueryPlan(kind="query", sql="SELECT 1"),
    )

    response = service.run("How many exemptions were there in August?")

    assert response.kind == "refusal"
    assert response.sql is None
    assert response.parameters == {}
    assert "application month" in response.refusal_reason
    assert response.answer == response.refusal_reason
    assert response.clarification is None
    assert provider.requests == []


@pytest.mark.parametrize("kind", ["clarification", "refusal"])
def test_query_service_returns_non_executable_plan_without_execution(tmp_path, kind):
    plan = (
        QueryPlan(kind="clarification", clarification="Which county do you mean?")
        if kind == "clarification"
        else QueryPlan(kind="refusal", refusal_reason="The dataset cannot answer that.")
    )
    service, _ = make_service(tmp_path, plan)

    response = service.run("Please answer this", request_id="req-2")

    assert response.kind == kind
    assert response.sql is None
    assert response.columns == ()
    assert response.returned_row_count is None
    assert response.answer


def test_query_service_rejects_blank_questions(tmp_path):
    service, _ = make_service(
        tmp_path,
        QueryPlan(kind="clarification", clarification="not reached"),
    )

    with pytest.raises(QueryServiceInputError):
        service.run("   ")


def test_query_service_propagates_query_plan_validation_errors(tmp_path):
    service, _ = make_service(
        tmp_path,
        QueryPlan(
            kind="query",
            sql="SELECT * FROM unknown_table LIMIT 1",
        ),
    )

    with pytest.raises(QueryPlanValidationError):
        service.run("Use an unknown field")


def test_query_service_attaches_rejected_sql_to_guardrail_error(tmp_path):
    rejected_sql = "SELECT * FROM unknown_table LIMIT 1"
    service, _ = make_service(
        tmp_path,
        QueryPlan(kind="query", sql=rejected_sql),
    )

    with pytest.raises(GuardrailError) as error:
        service.run("Use an unknown field")

    assert error.value.code == "unknown_table"
    assert error.value.sql == rejected_sql


def test_query_service_readiness_reports_database_schema_and_provider(tmp_path):
    service, _ = make_service(
        tmp_path,
        QueryPlan(kind="clarification", clarification="not reached"),
    )

    report = service.readiness()

    assert report.status == "ready"
    assert report.checks["database"]["available"] is True
    assert report.checks["schema"]["available"] is True
    assert report.checks["provider"]["available"] is True
