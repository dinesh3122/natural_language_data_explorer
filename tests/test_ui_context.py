from hmda_explorer.ui.context import build_conversation_context
from hmda_explorer.providers.contract import MAX_CONVERSATION_MESSAGE_CHARS


def exchange(index: int, *, kind: str = "query") -> list[dict]:
    return [
        {"role": "user", "content": f"Question {index}"},
        {
            "role": "assistant",
            "response": {
                "kind": kind,
                "answer": f"Answer {index}",
                "sql": "SELECT secret_sql FROM nowhere",
                "rows": [["secret row"]],
                "parameters": {"secret": "value"},
                "assumptions": ["secret assumption"],
            },
        },
    ]


def test_context_contains_only_the_last_five_complete_natural_language_exchanges():
    messages = [message for index in range(7) for message in exchange(index)]

    context = build_conversation_context(messages)

    assert context == [
        {"role": "user", "content": "Question 2"},
        {"role": "assistant", "content": "Answer 2"},
        {"role": "user", "content": "Question 3"},
        {"role": "assistant", "content": "Answer 3"},
        {"role": "user", "content": "Question 4"},
        {"role": "assistant", "content": "Answer 4"},
        {"role": "user", "content": "Question 5"},
        {"role": "assistant", "content": "Answer 5"},
        {"role": "user", "content": "Question 6"},
        {"role": "assistant", "content": "Answer 6"},
    ]

    assert "secret_sql" not in str(context)
    assert "secret row" not in str(context)
    assert "secret assumption" not in str(context)


def test_context_excludes_failed_and_refused_exchanges():
    messages = [
        *exchange(1),
        {"role": "user", "content": "Failed question"},
        {"role": "assistant", "error": "provider timed out"},
        *exchange(2, kind="refusal"),
        *exchange(3, kind="clarification"),
    ]

    context = build_conversation_context(messages)

    assert context == [
        {"role": "user", "content": "Question 1"},
        {"role": "assistant", "content": "Answer 1"},
        {"role": "user", "content": "Question 3"},
        {"role": "assistant", "content": "Answer 3"},
    ]


def test_context_excludes_incomplete_exchange():
    context = build_conversation_context(
        [{"role": "user", "content": "Pending question"}]
    )

    assert context == []


def test_long_breakdown_fits_next_request_and_remains_complete_in_chat():
    messages = exchange(1)
    answer = "long result " * 250
    messages[1]["response"]["answer"] = answer
    context = build_conversation_context(messages)
    assert context[-1]["content"] == answer[: MAX_CONVERSATION_MESSAGE_CHARS - 1] + "…"
    assert messages[1]["response"]["answer"] == answer
