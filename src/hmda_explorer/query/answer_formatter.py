"""Deterministic natural-language summaries for SQL execution results."""

from __future__ import annotations

import re
from numbers import Real
from typing import Any, Iterable

from .executor import ExecutionResult


class AnswerFormatter:
    """Summarize verified result data without asking a model to interpret it."""

    def __init__(self, *, max_row_text_chars: int = 4_000, max_value_length: int = 120):
        if max_row_text_chars <= 0 or max_value_length <= 0:
            raise ValueError("Answer formatting limits must be positive")
        self.max_row_text_chars = max_row_text_chars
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
            answer = self._format_scalar(result.columns[0], result.rows[0][0])
        elif len(result.rows) == 1:
            answer = self._format_single_row(result.columns, result.rows[0])
        else:
            rendered_rows = []
            remaining = self.max_row_text_chars
            for row in result.rows:
                line = self._format_row(result.columns, row)
                if len(line) > remaining:
                    break
                rendered_rows.append(line)
                remaining -= len(line) + 1  # newline between rows
            answer = f"The query returned {result.returned_row_count} rows."
            if len(rendered_rows) < len(result.rows):
                answer += f" Preview shows {len(rendered_rows)} of {result.returned_row_count} returned rows."
            answer = "\n".join([answer, *rendered_rows])

        if result.truncated:
            answer += " Additional rows were omitted by the result limit."

        # Assumptions are returned separately by the API and rendered in the
        # UI's expandable details section. Keeping them out of this sentence
        # makes the answer readable without hiding the provenance metadata.
        return answer

    def _format_scalar(self, column: str, value: Any) -> str:
        label = self._humanize_column(column)
        rendered = self._format_value(value, column=column)
        if self._is_count_column(column) and self._is_number(value):
            label = self._pluralize(label, value)
            return f"There {'was' if value == 1 else 'were'} {rendered} {label}."
        if self._is_percentage_column(column) and self._is_number(value):
            return f"The {label} was {rendered}%."
        return f"The result for {label} was {rendered}."

    def _format_single_row(
        self,
        columns: tuple[str, ...],
        row: tuple[Any, ...],
    ) -> str:
        summary = self._format_percentage_summary(columns, row)
        if summary is not None:
            return summary
        return f"The query returned 1 row: {self._format_row(columns, row)}."

    def _format_percentage_summary(
        self,
        columns: tuple[str, ...],
        row: tuple[Any, ...],
    ) -> str | None:
        values = dict(zip(columns, row))
        for percentage_column in columns:
            if not self._is_percentage_column(percentage_column):
                continue
            percentage = values[percentage_column]
            if not self._is_number(percentage):
                continue

            count_column = self._find_count_column(percentage_column, columns)
            if count_column is None or not self._is_number(values[count_column]):
                continue
            total_column = self._find_total_column(count_column, columns)
            if total_column is None or not self._is_number(values[total_column]):
                continue

            total_label = self._humanize_column(total_column)
            count_label = self._humanize_column(count_column)
            specific_label = count_label
            suffix = f" {total_label}"
            if count_label.endswith(suffix):
                specific_label = count_label[: -len(suffix)].strip()
            specific_label = specific_label or "matching records"
            verb = "was" if values[count_column] == 1 else "were"
            return (
                f"Of {self._format_value(values[total_column], column=total_column)} "
                f"{total_label}, {self._format_value(values[count_column], column=count_column)} "
                f"{verb} {self._capitalize(specific_label)} "
                f"({self._format_value(percentage, column=percentage_column)}%)."
            )
        return None

    @staticmethod
    def _find_count_column(
        percentage_column: str,
        columns: tuple[str, ...],
    ) -> str | None:
        base = re.sub(r"_(?:percentage|percent)$", "", percentage_column)
        candidates = (base, f"{base}s", f"{base}_count", f"{base}_number")
        return next((candidate for candidate in candidates if candidate in columns), None)

    def _find_total_column(
        self,
        count_column: str,
        columns: tuple[str, ...],
    ) -> str | None:
        total_columns = [
            column
            for column in columns
            if column.startswith("total_") or column.endswith("_total")
        ]
        if len(total_columns) == 1:
            return total_columns[0]

        count_label = self._humanize_column(count_column)
        matching = [
            column
            for column in total_columns
            if count_label.endswith(f" {self._humanize_column(column)}")
        ]
        return matching[0] if len(matching) == 1 else None

    def _format_row(self, columns: tuple[str, ...], row: tuple[Any, ...]) -> str:
        pairs = []
        for column, value in zip(columns, row):
            pairs.append(
                f"{self._humanize_column(column)}={self._format_value(value, column=column)}"
            )
        return ", ".join(pairs)

    @staticmethod
    def _humanize_column(column: str) -> str:
        label = re.sub(r"[_-]+", " ", column).strip()
        if label.startswith("total "):
            label = label[len("total ") :]
        for suffix in (" percentage", " percent", " count", " number"):
            if label.endswith(suffix):
                label = label[: -len(suffix)]
                break
        return label or "result"

    @staticmethod
    def _is_count_column(column: str) -> bool:
        return column.startswith("total_") or column.endswith(("_count", "_number"))

    @staticmethod
    def _is_percentage_column(column: str) -> bool:
        return column.endswith(("_percentage", "_percent"))

    @staticmethod
    def _is_number(value: Any) -> bool:
        return isinstance(value, Real) and not isinstance(value, bool)

    @staticmethod
    def _capitalize(value: str) -> str:
        return value[:1].upper() + value[1:]

    @staticmethod
    def _pluralize(label: str, value: Any) -> str:
        if value == 1 or label.endswith("s"):
            return label
        if label.endswith(("x", "z", "ch", "sh")):
            return label + "es"
        if label.endswith("y") and len(label) > 1 and label[-2] not in "aeiou":
            return label[:-1] + "ies"
        return label + "s"

    def _format_value(self, value: Any, *, column: str | None = None) -> str:
        if value is None:
            rendered = "NULL"
        elif isinstance(value, bool):
            rendered = "true" if value else "false"
        elif self._is_number(value):
            if column is not None and self._is_percentage_column(column):
                rendered = f"{float(value):,.1f}"
            elif isinstance(value, float) and not value.is_integer():
                rendered = f"{value:,.2f}".rstrip("0").rstrip(".")
            else:
                rendered = f"{int(value):,}"
        else:
            rendered = str(value)
        if len(rendered) > self.max_value_length:
            return rendered[: self.max_value_length - 1] + "…"
        return rendered
