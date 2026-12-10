from fastapi.testclient import TestClient

from hmda_explorer.providers.contract import QueryPlanValidationError
from hmda_explorer.query.service import QueryServiceResponse, ReadinessReport
from hmda_explorer.api.router import create_app


class StubService:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error

    def run(self, question, request_id=None):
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


def test_api_rejects_invalid_request_shape():
    client = TestClient(create_app(StubService(response=response())))

    result = client.post("/api/v1/query", json={"question": ""})

    assert result.status_code == 422
    assert result.json()["error"]["type"] == "request_validation"
