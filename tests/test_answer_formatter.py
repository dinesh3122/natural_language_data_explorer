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


def test_breakdown_covers_all_groups_in_returned_order():
    rows = [(label, n) for n, label in enumerate(["Z", "Y", "W", "A"])]
    answer = AnswerFormatter().format(result(["group", "loans"], rows))
    assert answer.splitlines()[1:] == [f"group={label}, loans={n}" for label, n in rows]
    assert "Preview" not in answer


def test_preview_counts_only_whole_rows_and_distinguishes_executor_truncation():
    groups = result(["group"], [["A"], ["B"], ["C"]], truncated=True)
    answer = AnswerFormatter(max_row_text_chars=len("group=A\ngroup=B")).format(groups)
    assert "Preview shows 2 of 3 returned rows" in answer
    assert "group=A\ngroup=B" in answer and "group=C" not in answer
    assert "Additional rows were omitted by the result limit." in answer
    assert "Preview shows 0 of 3" in AnswerFormatter(max_row_text_chars=1).format(groups)
