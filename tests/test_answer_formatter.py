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

    assert answer == "There were 208,881 applications."


def test_answer_formatter_explains_count_and_percentage_together():
    answer = AnswerFormatter().format(
        result(
            [
                "total_primary_applicants",
                "hispanic_primary_applicants",
                "hispanic_primary_applicant_percentage",
            ],
            [[208881, 0, 0.0]],
        )
    )

    assert answer == "Of 208,881 primary applicants, 0 were Hispanic (0.0%)."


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
    assert "Counts use one row per application" not in answer
