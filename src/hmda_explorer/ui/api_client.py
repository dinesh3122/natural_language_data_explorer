"""Small HTTP client for the Streamlit-to-FastAPI boundary."""

from __future__ import annotations

import os
from typing import Any, Mapping

import httpx


DEFAULT_API_URL = "http://127.0.0.1:8000"


class APIClientError(RuntimeError):
    """Raised when the API cannot return a usable query response."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_type: str | None = None,
        code: str | None = None,
        sql: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_type = error_type
        self.code = code
        self.sql = sql


class HMDAApiClient:
    """Call the public FastAPI contract without reaching into application internals."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout_seconds: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ):
        if timeout_seconds <= 0:
            raise ValueError("API timeout must be positive")
        configured_url = base_url or os.getenv("HMDA_API_URL", DEFAULT_API_URL)
        self.base_url = configured_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def query(
        self,
        question: str,
        *,
        request_id: str | None = None,
        field_selection: str | None = None,
        conversation: list[Mapping[str, str]] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"question": question}
        if request_id is not None:
            payload["request_id"] = request_id
        if field_selection is not None:
            payload["field_selection"] = field_selection
        if conversation:
            payload["conversation"] = list(conversation)
        return self._request("POST", "/api/v1/query", json=payload, raise_on_error=True)

    def readiness(self) -> dict[str, Any]:
        """Return readiness even when the API reports HTTP 503 not-ready."""
        return self._request("GET", "/health/ready", raise_on_error=False)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: Mapping[str, Any] | None = None,
        raise_on_error: bool,
    ) -> dict[str, Any]:
        try:
            with httpx.Client(
                base_url=self.base_url,
                timeout=self.timeout_seconds,
                transport=self.transport,
            ) as client:
                response = client.request(method, path, json=json)
        except httpx.TimeoutException as exc:
            raise APIClientError("The API request timed out") from exc
        except httpx.HTTPError as exc:
            raise APIClientError("Could not reach the API") from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise APIClientError(
                "The API returned an invalid response",
                status_code=response.status_code,
            ) from exc
        if not isinstance(body, dict):
            raise APIClientError(
                "The API returned an invalid response",
                status_code=response.status_code,
            )

        if raise_on_error and response.status_code >= 400:
            error = body.get("error")
            if isinstance(error, Mapping):
                raise APIClientError(
                    str(error.get("message", "The API rejected the request")),
                    status_code=response.status_code,
                    error_type=str(error.get("type")) if error.get("type") else None,
                    code=str(error.get("code")) if error.get("code") else None,
                    sql=str(error.get("sql")) if error.get("sql") else None,
                )
            raise APIClientError(
                "The API rejected the request",
                status_code=response.status_code,
            )
        return body
