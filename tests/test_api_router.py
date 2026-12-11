from fastapi.testclient import TestClient

from hmda_explorer.providers.contract import (
    ProviderTimeoutError,
    QueryPlanValidationError,
)
from hmda_explorer.query.guardrails import GuardrailError
from hmda_explorer.query.service import QueryServiceResponse, ReadinessReport
from hmda_explorer.api.router import create_app


class StubService:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.conversation = None
        self.field_selection = None

    def run(self, question, request_id=None, conversation=(), field_selection=None):
        self.conversation = conversation
        self.field_selection = field_selection
        if self.error:
            raise self.error
        return self.response

    def readiness(self):
        return ReadinessReport(
            status="ready",
            checks={
                "database": {"available": True},
                "schema": {"available": True},
                "provider": {"available": True},
            },
        )


def response():
    return QueryServiceResponse(
        request_id="req-1",
        question="How many applications?",
        kind="query",
        answer="The query returned application_count=2.",
        sql="SELECT COUNT(*) AS application_count FROM v_hmda_applications",
        parameters={},
        columns=("application_count",),
        rows=((2,),),
        returned_row_count=1,
        truncated=False,
        elapsed_ms=2.0,
    )


def test_api_query_and_health_routes():
    client = TestClient(create_app(StubService(response=response())))

    live = client.get("/health/live")
    ready = client.get("/health/ready")
    query = client.post(
        "/api/v1/query",
        json={"question": "How many applications?", "request_id": "req-1"},
    )

    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert query.status_code == 200
    assert query.json()["sql"].startswith("SELECT COUNT")
    assert query.json()["rows"] == [[2]]


def test_api_maps_query_plan_validation_to_422():
    client = TestClient(
        create_app(
            StubService(
                error=QueryPlanValidationError("invalid generated plan")
            )
        )
    )

    response = client.post("/api/v1/query", json={"question": "Bad query"})

    assert response.status_code == 422
    assert response.json()["error"]["type"] == "query_plan_validation"


def test_api_redacts_provider_timeout_details():
    secret_detail = "provider prompt secret: sk-test-not-for-response"
    client = TestClient(
        create_app(StubService(error=ProviderTimeoutError(secret_detail)))
    )

    response = client.post("/api/v1/query", json={"question": "Slow query"})

    assert response.status_code == 504
    assert response.json() == {
        "error": {
            "type": "provider_timeout",
            "message": "The model provider timed out",
        }
    }
    assert secret_detail not in response.text


def test_api_includes_rejected_sql_in_query_plan_validation_error():
    rejected_sql = "SELECT COUNT(*) FROM unknown_table"
    client = TestClient(
        create_app(
            StubService(
                error=GuardrailError(
                    "unknown_table",
                    "Table is not allowlisted: unknown_table",
                    sql=rejected_sql,
                )
            )
        )
    )

    response = client.post("/api/v1/query", json={"question": "Hispanic share"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unknown_table"
    assert response.json()["error"]["sql"] == rejected_sql


def test_api_rejects_invalid_request_shape():
    client = TestClient(create_app(StubService(response=response())))

    result = client.post("/api/v1/query", json={"question": ""})

    assert result.status_code == 422
    assert result.json()["error"]["type"] == "request_validation"


def test_api_forwards_natural_language_conversation_context():
    service = StubService(response=response())
    client = TestClient(create_app(service))

    result = client.post(
        "/api/v1/query",
        json={
            "question": "What about Santa Barbara?",
            "conversation": [
                {"role": "user", "content": "How many applications were approved?"},
                {"role": "assistant", "content": "There were 12 applications."},
            ],
        },
    )

    assert result.status_code == 200
    assert [(item.role, item.content) for item in service.conversation] == [
        ("user", "How many applications were approved?"),
        ("assistant", "There were 12 applications."),
    ]


def test_api_forwards_structured_field_selection():
    service = StubService(response=response())
    client = TestClient(create_app(service))

    result = client.post(
        "/api/v1/query",
        json={
            "question": "How many applications had an interest rate above 9?",
            "field_selection": "interest_rate_numeric",
        },
    )

    assert result.status_code == 200
    assert service.field_selection == "interest_rate_numeric"


def test_api_rejects_more_than_five_conversation_exchanges():
    client = TestClient(create_app(StubService(response=response())))
    conversation = [
        {"role": role, "content": f"{role} message {index}"}
        for index in range(11)
        for role in (("user", "assistant")[index % 2],)
    ]

    result = client.post(
        "/api/v1/query",
        json={"question": "Follow up", "conversation": conversation},
    )

    assert result.status_code == 422
    assert result.json()["error"]["type"] == "request_validation"


def test_api_rejects_incomplete_conversation_exchange():
    client = TestClient(create_app(StubService(response=response())))

    result = client.post(
        "/api/v1/query",
        json={
            "question": "Follow up",
            "conversation": [{"role": "user", "content": "Prior question"}],
        },
    )

    assert result.status_code == 422
    assert result.json()["error"]["type"] == "request_validation"
