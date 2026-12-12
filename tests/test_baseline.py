from types import SimpleNamespace
import json
from pathlib import Path
from shutil import copytree

import pytest

from evals.baseline import follow_up_input, compare_table, record_turn
from evals.report import report, selected_cases
from hmda_explorer.query.executor import ExecutionResult
from hmda_explorer.query.service import QueryService
from hmda_explorer.query.query_plan import QueryPlan
from hmda_explorer.providers.contract import AnswerGenerationError
from hmda_explorer.schema import load_schema


def test_table_scoring_preserves_order_duplicates_and_null():
    expected = {"columns": ["county", "mean"], "rows": [["LA", None], ["SB", 1.123456789]]}
    actual = {"columns": ["avg", "location"], "rows": [[1.1234567891, "SB"], [None, "LA"]]}
    assert compare_table(actual, expected, ordered=False)
    assert not compare_table(actual, expected, ordered=True)
    actual["rows"][1] = actual["rows"][0]
    assert not compare_table(actual, expected, ordered=False)
    assert not compare_table({"columns": ["n"], "rows": [[None]]},
                             {"columns": ["n"], "rows": [[0]]}, ordered=False)


def test_follow_up_only_uses_offered_button():
    case = {"id": "C04", "question": "Average costs?", "follow_up": {"field_selection": "cost", "user_reply": "Use cost"}}
    root = {"kind": "clarification", "answer": "Which cost?", "options": []}
    question, history, field = follow_up_input(case, root)
    assert (question, field) == ("Use cost", None)
    assert [m.content for m in history] == ["Average costs?", "Which cost?"]
    root["options"] = [{"id": "cost", "label": "Median cost", "operation": "median"}]
    assert follow_up_input(case, root) == ("Use cost", history, None)
    root["options"].append({"id": "cost", "label": "Mean cost", "operation": "mean"})
    assert follow_up_input(case, root) == ("Mean cost", history, "cost")
    root["kind"] = "query"
    assert follow_up_input(case, root) is None


def test_trace_distinguishes_synthesis_from_fallback():
    plan = QueryPlan(kind="query", sql="SELECT COUNT(*) AS applications FROM v_hmda_applications")
    class Provider:
        fail = False

        def generate(self, request):
            return SimpleNamespace(plan=plan)

        def generate_answer(self, request):
            if self.fail:
                raise AnswerGenerationError("unavailable")
            return SimpleNamespace(answer="The application count was {{r1c1}}.")

    provider = Provider()
    executor = SimpleNamespace(execute=lambda q: ExecutionResult(("applications",), ((3,),), 1, False, 1))
    service = QueryService(provider=provider, executor=executor, catalog=load_schema(),
                           schema_retriever=SimpleNamespace(retrieve=lambda q: SimpleNamespace(
                               decision="proceed", schema=load_schema().prompt_schema(), semantic_used=False)))
    turn = record_turn(service, "How many applications?", (), None)
    assert turn["confidence"] == 1 and turn["execution"] == "succeeded"
    assert turn["answer_source"] == "llm" and turn["formatter_text"] != turn["answer"]
    assert turn["answer_template"] == "The application count was {{r1c1}}."
    assert turn["answer"] == "The application count was 3."
    provider.fail = True
    fallback = record_turn(service, "How many applications?", (), None)
    assert fallback["answer_source"] == "formatter_fallback"
    assert fallback["formatter_text"] == fallback["answer"]


def test_published_report_rebuilds_offline_and_rejects_stale_review(tmp_path):
    directory = tmp_path / "run"
    copytree(Path(__file__).resolve().parents[1] / "evals/results/v1-baseline", directory)
    published = (directory / "report.md").read_text()
    report(directory)
    assert (directory / "report.md").read_text() == published
    # Keep each JSON line valid while changing the assessed bytes.
    journal = directory / "cases.jsonl"
    journal.write_text(" " + journal.read_text())
    with pytest.raises(ValueError, match="different run"):
        report(directory)


def test_pilot_uses_selected_case_denominators_and_rejects_incomplete_journal(tmp_path):
    base = Path(__file__).resolve().parents[1] / "evals/results/v1-baseline"
    config = json.loads((base / "config.json").read_text())
    config["case_ids"] = ["Q04", "C06"]
    (tmp_path / "config.json").write_text(json.dumps(config))
    records = [json.loads(line) for line in (base / "cases.jsonl").read_text().splitlines()]
    journal = tmp_path / "cases.jsonl"
    journal.write_text("\n".join(json.dumps(r) for r in selected_cases(records, config["case_ids"])))
    report(tmp_path)
    result = (tmp_path / "report.md").read_text()
    assert "2 independent questions" in result
    assert "matching unrounded table and projection | 1/1" in result
    assert "/1 scripted" in result
    journal.write_text(journal.read_text().splitlines()[0])
    with pytest.raises(ValueError, match="every configured case"):
        report(tmp_path)
