"""Streamlit chat UI for the HMDA natural-language explorer."""

from __future__ import annotations

import os

import streamlit as st

from hmda_explorer.ui.api_client import APIClientError, HMDAApiClient
from hmda_explorer.ui.context import build_conversation_context
from hmda_explorer.ui.rendering import (
    dataset_coverage,
    render_error,
    render_readiness,
    render_response,
)


def _client() -> HMDAApiClient:
    return HMDAApiClient(os.getenv("HMDA_API_URL"))


def _show_sidebar(client: HMDAApiClient) -> None:
    with st.sidebar:
        st.header("Dataset")
        st.caption(dataset_coverage())
        st.divider()
        st.header("Service status")
        try:
            render_readiness(st, client.readiness())
        except APIClientError as error:
            render_error(st, error)
        st.divider()
        if st.button("Clear conversation", use_container_width=True):
            st.session_state.messages = []
            st.rerun()


def _submit_field_selection(
    client: HMDAApiClient,
    *,
    original_question: str,
    option: dict[str, str],
    prior_messages: list[dict],
) -> None:
    """Resume a clarification using the option's stable schema-field ID."""
    st.session_state.messages.append(
        {"role": "user", "content": f"Use {option['label']}"}
    )
    try:
        response = client.query(
            original_question,
            field_selection=option["id"],
            conversation=build_conversation_context(prior_messages),
        )
    except APIClientError as error:
        st.session_state.messages.append({"role": "assistant", "error": error})
    else:
        st.session_state.messages.append(
            {"role": "assistant", "response": response}
        )
    st.rerun()


def main() -> None:
    st.set_page_config(
        page_title="HMDA Data Explorer",
        page_icon="🏠",
        layout="wide",
    )
    st.title("HMDA natural-language data explorer")
    st.caption(dataset_coverage())
    st.write("Ask a question about the 2024 mortgage applications in the dataset.")

    if "messages" not in st.session_state:
        st.session_state.messages = []

    client = _client()
    _show_sidebar(client)

    for message_index, message in enumerate(st.session_state.messages):
        with st.chat_message(message["role"]):
            if message["role"] == "user":
                st.markdown(message["content"])
            elif "error" in message:
                render_error(st, message["error"])
            else:
                response = message["response"]
                render_response(st, response)
                options = response.get("options") or []
                if (
                    response.get("kind") == "clarification"
                    and options
                    and message_index == len(st.session_state.messages) - 1
                    and message_index > 0
                    and st.session_state.messages[message_index - 1].get("role")
                    == "user"
                ):
                    st.caption("Choose an interpretation to continue:")
                    original_question = st.session_state.messages[
                        message_index - 1
                    ]["content"]
                    prior_messages = st.session_state.messages[: message_index - 1]
                    for option in options:
                        if not isinstance(option, dict):
                            continue
                        label = str(option.get("label", option.get("id", "")))
                        option_id = str(option.get("id", ""))
                        if not option_id:
                            continue
                        if st.button(
                            label,
                            key=f"field-option-{message_index}-{option_id}",
                            help=str(option.get("description", "")),
                            use_container_width=True,
                        ):
                            _submit_field_selection(
                                client,
                                original_question=original_question,
                                option={
                                    "id": option_id,
                                    "label": label,
                                },
                                prior_messages=prior_messages,
                            )

    question = st.chat_input("Ask about the HMDA applications...")
    if not question:
        return

    conversation = build_conversation_context(st.session_state.messages)
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        with st.spinner("Querying the HMDA data..."):
            try:
                response = client.query(question, conversation=conversation)
            except APIClientError as error:
                st.session_state.messages.append({"role": "assistant", "error": error})
                render_error(st, error)
            else:
                st.session_state.messages.append(
                    {"role": "assistant", "response": response}
                )
                render_response(st, response)


if __name__ == "__main__":
    main()
