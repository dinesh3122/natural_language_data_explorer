import json

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from hmda_explorer.ui.api_client import APIClientError, HMDAApiClient


def client_for(handler):
    transport = httpx.MockTransport(handler)
    return HMDAApiClient(
        base_url="http://testserver",
        transport=transport,
    )


@pytest.mark.parametrize("click", [True, False], ids=["button", "typed-reply"])
def test_clarification_buttons_are_immediately_actionable(monkeypatch, click):
    from hmda_explorer.ui import app

    question = "Compare costs for the coastal county."
    clarification = "Do you want the mean or median cost?"
    label = "Median reported cost"
    queries = []

    def handle(request):
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready"})
        queries.append(json.loads(request.content))
        if len(queries) == 1:
            return httpx.Response(200, json={
                "kind": "clarification", "answer": clarification,
                "options": [{"id": "cost_numeric", "label": label}],
            })
        return httpx.Response(200, json={"kind": "query", "answer": "42"})

    monkeypatch.setattr(app, "_client", lambda: client_for(handle))
    ui = AppTest.from_string("from hmda_explorer.ui.app import main\nmain()").run()
    ui.chat_input[0].set_value(question).run()
    assert [button.label for button in ui.chat_message[-1].button] == [label]
    if click:
        ui.chat_message[-1].button[0].click().run()
    else:
        ui.chat_input[0].set_value(label).run()
    assert not ui.exception
    assert ui.chat_message[-1].markdown[0].value == "42"
    assert all(not message.button for message in ui.chat_message)
    ui.run()
    expected_reply = {
        "question": label,
        "conversation": [
            {"role": "user", "content": question},
            {"role": "assistant", "content": clarification},
        ],
    }
    if click:
        expected_reply["field_selection"] = "cost_numeric"
    assert queries == [{"question": question}, expected_reply]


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
