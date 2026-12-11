"""Build sanitized conversational context from Streamlit UI messages."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from hmda_explorer.providers.contract import MAX_CONVERSATION_MESSAGE_CHARS


def build_conversation_context(
    messages: Sequence[Mapping[str, Any]],
    *,
    max_exchanges: int = 5,
) -> list[dict[str, str]]:
    """Return recent complete UI exchanges as natural-language messages.

    SQL, parameters, result rows, assumptions, errors, and refusals are
    intentionally excluded. An incomplete or failed exchange is not sent to
    the provider.
    """
    if max_exchanges <= 0:
        raise ValueError("max_exchanges must be positive")

    exchanges: list[tuple[str, str]] = []
    pending_user: str | None = None
    for message in messages:
        role = message.get("role")
        if role == "user":
            content = message.get("content")
            pending_user = content.strip() if isinstance(content, str) else None
            continue
        if role != "assistant" or pending_user is None:
            continue

        response = message.get("response")
        if isinstance(response, Mapping):
            kind = response.get("kind", "query")
            answer = response.get("answer")
            if (
                kind in {"query", "clarification"}
                and isinstance(answer, str)
                and answer.strip()
            ):
                history_answer = answer.strip()
                if len(history_answer) > MAX_CONVERSATION_MESSAGE_CHARS:
                    history_answer = history_answer[: MAX_CONVERSATION_MESSAGE_CHARS - 1] + "…"
                exchanges.append((pending_user, history_answer))
        pending_user = None

    recent = exchanges[-max_exchanges:]
    return [
        {"role": role, "content": content}
        for question, answer in recent
        for role, content in (("user", question), ("assistant", answer))
    ]
