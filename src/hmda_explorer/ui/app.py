"""Streamlit chat UI for the HMDA natural-language explorer."""

from __future__ import annotations

import os
from typing import Any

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


def _render_assistant_response(response: dict[str, Any], message_index: int) -> None:
    render_response(st, response)
    options = response.get("options") or []
    if (
        message_index != len(st.session_state.messages) - 1
        or response.get("kind") != "clarification"
        or not options
    ):
        return
    st.caption("Choose an interpretation to continue:")
    for index, option in enumerate(options):
        if not isinstance(option, dict) or not option.get("id"):
            continue
        label = str(option.get("label", option["id"]))
        st.button(
            label,
            key=f"field-option-{message_index}-{index}",
            help=str(option.get("description", "")),
            use_container_width=True,
            on_click=st.session_state.update,
            kwargs={"selected_choice": (label, str(option["id"]))},
        )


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

    question = st.chat_input("Ask about the HMDA applications...")
    field_selection = None
    selected_choice = st.session_state.pop("selected_choice", None)
    if selected_choice is not None:
        question, field_selection = selected_choice
    if question:
        conversation = build_conversation_context(st.session_state.messages)
        st.session_state.messages.append({"role": "user", "content": question})

    for message_index, message in enumerate(st.session_state.messages):
        with st.chat_message(message["role"]):
            if message["role"] == "user":
                st.markdown(message["content"])
            elif "error" in message:
                render_error(st, message["error"])
            else:
                _render_assistant_response(message["response"], message_index)

    if not question:
        return

    with st.chat_message("assistant"):
        with st.spinner("Querying the HMDA data..."):
            try:
                response = client.query(
                    question, conversation=conversation, field_selection=field_selection
                )
            except APIClientError as error:
                st.session_state.messages.append({"role": "assistant", "error": error})
                render_error(st, error)
            else:
                st.session_state.messages.append(
                    {"role": "assistant", "response": response}
                )
                _render_assistant_response(response, len(st.session_state.messages) - 1)


if __name__ == "__main__":
    main()
