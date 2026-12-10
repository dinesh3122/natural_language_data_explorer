"""Deterministic natural-language summaries for SQL execution results."""

from __future__ import annotations

from typing import Any, Iterable

from .executor import ExecutionResult


class AnswerFormatter:
    """Summarize verified result data without asking a model to interpret it."""

    def __init__(self, *, preview_rows: int = 3, max_value_length: int = 120):
        if preview_rows <= 0 or max_value_length <= 0:
            raise ValueError("Answer formatting limits must be positive")
        self.preview_rows = preview_rows
        self.max_value_length = max_value_length

    def format(
        self,
        result: ExecutionResult,
        *,
        assumptions: Iterable[str] = (),
    ) -> str:
        if not result.rows:
            answer = "No matching records were found."
        elif len(result.rows) == 1 and len(result.columns) == 1:
            values = self._format_row(result.columns, result.rows[0])
            answer = f"The query returned {values}."
        elif len(result.rows) == 1:
            values = self._format_row(result.columns, result.rows[0])
            answer = f"The query returned 1 row: {values}."
        else:
            row_word = "row" if result.returned_row_count == 1 else "rows"
            answer = f"The query returned {result.returned_row_count} {row_word}."
            preview = [
                self._format_row(result.columns, row)
                for row in result.rows[: self.preview_rows]
            ]
            answer += " Preview: " + "; ".join(preview) + "."

        if result.truncated:
            answer += " Additional rows were omitted by the result limit."

        cleaned_assumptions = [
            item.strip().rstrip(".") for item in assumptions if item.strip()
        ]
        if cleaned_assumptions:
            answer += " Assumption: " + "; ".join(cleaned_assumptions) + "."
        return answer

    def _format_row(self, columns: tuple[str, ...], row: tuple[Any, ...]) -> str:
        pairs = []
        for column, value in zip(columns, row):
            pairs.append(f"{column}={self._format_value(value)}")
        return ", ".join(pairs)

    def _format_value(self, value: Any) -> str:
        if value is None:
            rendered = "NULL"
        elif isinstance(value, bool):
            rendered = "true" if value else "false"
        else:
            rendered = str(value)
        if len(rendered) > self.max_value_length:
            return rendered[: self.max_value_length - 1] + "…"
        return rendered
