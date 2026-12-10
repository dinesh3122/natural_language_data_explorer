from hmda_explorer.query.answer_formatter import AnswerFormatter
from hmda_explorer.query.executor import ExecutionResult


def result(columns, rows, *, truncated=False):
    return ExecutionResult(
        columns=tuple(columns),
        rows=tuple(tuple(row) for row in rows),
        returned_row_count=len(rows),
        truncated=truncated,
        elapsed_ms=1.5,
    )


def test_answer_formatter_summarizes_scalar_result():
    answer = AnswerFormatter().format(
        result(
            ["application_count"],
            [[208881]],
        )
    )

    assert answer == "The query returned application_count=208881."


def test_answer_formatter_handles_empty_and_truncated_results():
    assert AnswerFormatter().format(result(["county_name"], [])) == (
        "No matching records were found."
    )
    answer = AnswerFormatter().format(
        result(["county_name", "application_count"], [["Los Angeles County", 10]], truncated=True),
        assumptions=("Counts use one row per application.",),
    )
    assert "The query returned 1 row:" in answer
    assert "Additional rows were omitted" in answer
    assert "Assumption: Counts use one row per application." in answer
