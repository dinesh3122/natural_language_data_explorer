import json

import httpx
import pytest

from hmda_explorer.ui.api_client import APIClientError, HMDAApiClient


def client_for(handler):
    transport = httpx.MockTransport(handler)
    return HMDAApiClient(
        base_url="http://testserver",
        transport=transport,
    )


def test_api_client_posts_query_and_returns_response():
    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/api/v1/query"
        assert json.loads(request.content) == {
            "question": "How many applications?",
            "request_id": "req-1",
        }
        return httpx.Response(
            200,
            json={"kind": "query", "answer": "2", "request_id": "req-1"},
        )

    response = client_for(handler).query(
        "How many applications?", request_id="req-1"
    )

    assert response["answer"] == "2"


def test_api_client_exposes_structured_api_errors():
    client = client_for(
        lambda request: httpx.Response(
            422,
            json={
                "error": {
                    "type": "query_plan_validation",
                    "message": "Unknown column",
                    "code": "unknown_column",
                    "sql": "SELECT co FROM v_hmda_applications LIMIT 1",
                }
            },
        )
    )

    with pytest.raises(APIClientError) as error:
        client.query("Bad question")

    assert error.value.status_code == 422
    assert error.value.error_type == "query_plan_validation"
    assert error.value.code == "unknown_column"
    assert error.value.sql == "SELECT co FROM v_hmda_applications LIMIT 1"
    assert str(error.value) == "Unknown column"


def test_api_client_posts_conversation_context():
    def handler(request):
        assert json.loads(request.content) == {
            "question": "What about Santa Barbara?",
            "conversation": [
                {
                    "role": "user",
                    "content": "How many applications were approved?",
                },
                {"role": "assistant", "content": "There were 12 applications."},
            ],
        }
        return httpx.Response(
            200,
            json={"kind": "query", "answer": "4", "request_id": "req-2"},
        )

    response = client_for(handler).query(
        "What about Santa Barbara?",
        conversation=[
            {
                "role": "user",
                "content": "How many applications were approved?",
            },
            {"role": "assistant", "content": "There were 12 applications."},
        ],
    )

    assert response["answer"] == "4"


def test_api_client_posts_field_selection():
    def handler(request):
        assert json.loads(request.content) == {
            "question": "How many applications had an interest rate above 9?",
            "field_selection": "interest_rate_numeric",
        }
        return httpx.Response(
            200,
            json={"kind": "query", "answer": "2", "request_id": "req-3"},
        )

    response = client_for(handler).query(
        "How many applications had an interest rate above 9?",
        field_selection="interest_rate_numeric",
    )

    assert response["answer"] == "2"


def test_api_client_returns_not_ready_health_payload():
    client = client_for(
        lambda request: httpx.Response(
            503,
            json={"status": "not_ready", "checks": {"provider": {"available": False}}},
        )
    )

    response = client.readiness()

    assert response["status"] == "not_ready"


def test_api_client_maps_transport_failures():
    def handler(request):
        raise httpx.ConnectError("connection failed")

    with pytest.raises(APIClientError, match="Could not reach the API"):
        client_for(handler).query("Hello")
