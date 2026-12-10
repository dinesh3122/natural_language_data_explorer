"""Read-only SQLite execution for validated query plans."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .guardrails import ValidatedQuery


class ExecutionError(RuntimeError):
    """Raised when a validated query cannot be executed safely."""

    def __init__(self, message: str, *, sql: str | None = None):
        super().__init__(message)
        self.sql = sql


class ExecutionTimeoutError(ExecutionError):
    """Raised when SQLite exceeds the execution time budget."""


@dataclass(frozen=True)
class ExecutionResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    returned_row_count: int
    truncated: bool
    elapsed_ms: float


class ReadOnlyExecutor:
    """Execute only validated SQL against a read-only SQLite connection."""

    def __init__(
        self,
        database_path: Path | str,
        *,
        timeout_seconds: float = 5.0,
        max_rows: int = 100,
        max_cells: int = 10_000,
    ):
        if timeout_seconds <= 0 or max_rows <= 0 or max_cells <= 0:
            raise ValueError("Execution budgets must be positive")
        self.database_path = Path(database_path)
        self.timeout_seconds = timeout_seconds
        self.max_rows = max_rows
        self.max_cells = max_cells

    def execute(self, query: ValidatedQuery) -> ExecutionResult:
        started = time.perf_counter()
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                f"file:{self.database_path}?mode=ro",
                uri=True,
            )
            deadline = time.monotonic() + self.timeout_seconds

            def progress_handler() -> int:
                return int(time.monotonic() >= deadline)

            connection.set_progress_handler(progress_handler, 1_000)
            connection.execute("PRAGMA query_only = ON")
            cursor = connection.execute(query.sql, dict(query.parameters))
            columns = tuple(description[0] for description in cursor.description or ())
            row_limit = min(self.max_rows, max(1, self.max_cells // max(1, len(columns))))
            rows = cursor.fetchmany(row_limit + 1)
            truncated = len(rows) > row_limit
            if truncated:
                rows = rows[:row_limit]
            return ExecutionResult(
                columns=columns,
                rows=tuple(tuple(row) for row in rows),
                returned_row_count=len(rows),
                truncated=truncated,
                elapsed_ms=(time.perf_counter() - started) * 1000,
            )
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc).lower():
                raise ExecutionTimeoutError(
                    "Query exceeded the execution time budget",
                    sql=query.sql,
                ) from exc
            raise ExecutionError(
                "SQLite rejected the validated query",
                sql=query.sql,
            ) from exc
        except sqlite3.Error as exc:
            raise ExecutionError(
                "SQLite failed to execute the validated query",
                sql=query.sql,
            ) from exc
        finally:
            if connection is not None:
                connection.set_progress_handler(None, 0)
                connection.close()
