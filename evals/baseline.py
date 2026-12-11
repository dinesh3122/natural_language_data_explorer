"""Run one pass through the same synchronous query service used by FastAPI."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import copy
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import local
from time import perf_counter
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from evals.verify import BENCHMARK, DATABASE, same_value
from evals.report import report
from hmda_explorer.api.router import _default_service
from hmda_explorer.config import DEFAULT_MANIFEST
from hmda_explorer.providers.contract import ConversationMessage, ProviderError, QueryPlanValidationError
from hmda_explorer.query.executor import ExecutionError
from hmda_explorer.query.guardrails import GuardrailError
from hmda_explorer.query.schema_retrieval import SchemaRetrievalError
from hmda_explorer.query.service import MIN_QUERY_CONFIDENCE

# Only these questions request an order in their returned rows. The benchmark
# frequently sorts reference SQL merely to make the frozen snapshot stable.
ORDERED = {"Q03", "Q15", "Q38", "Q45", "C10-follow"}


def compare_table(actual, expected, *, ordered):
    """Compare the requested projection, accepting aliases and reordered columns."""
    width = len(expected["columns"])
    rows, gold = actual["rows"], expected["rows"]
    if len(rows) != len(gold) or len(actual["columns"]) != width or actual.get("truncated"):
        return False
    # Use a single column mapping for the whole table. The frozen references
    # have at most four columns. Preserve duplicate rows and label associations.
    for indices in permutations(range(width)):
        remaining = list(gold)
        for row in rows:
            candidates = remaining[:1] if ordered else remaining
            match = next((i for i, target in enumerate(candidates)
                          if all(same_value(row[j], value)
                                 for j, value in zip(indices, target))), None)
            if match is None:
                break
            remaining.pop(match)
        else:
            return True
    return False


def record_turn(service, question, conversation, field_selection):
    """Observe production boundaries using request-local delegates."""
    turn = dict(question=question, conversation=[asdict(m) for m in conversation],
                field_selection=field_selection, retrieval="not_reached", schema_fields=[],
                generated_sql=None, parameters={}, confidence=None, guardrail="not_reached",
                execution="not_attempted", formatter_text=None, answer_source=None)
    scoped = copy(service)
    retriever = service.schema_retriever

    def retrieve(text):
        result = retriever.retrieve(text)
        turn["retrieval"] = "hybrid" if result.semantic_used else "lexical"
        return result

    def selected(fields):
        turn["retrieval"] = "button"
        return retriever.schema_for_fields(fields)

    def generate(request):
        turn["schema_fields"] = [f["name"] for f in request.schema]
        plan_result = service.provider.generate(request)
        plan = plan_result.plan
        turn.update(plan_kind=plan.kind, generated_sql=plan.sql, confidence=plan.confidence,
                    parameters=dict(plan.parameters), assumptions=list(plan.assumptions))
        return plan_result

    def execute(validated):
        turn.update(guardrail="allowed", executed_sql=validated.sql, execution="attempted")
        result = service.executor.execute(validated)
        turn.update(execution="succeeded", columns=result.columns, rows=result.rows,
                    truncated=result.truncated, sqlite_ms=round(result.elapsed_ms, 1))
        return result

    def answer(request):
        turn["formatter_text"] = request.formatted_result
        try:
            result = service.provider.generate_answer(request)
        except (ProviderError, NotImplementedError) as exc:
            turn.update(answer_source="formatter_fallback", synthesis_error=type(exc).__name__)
            raise
        turn["answer_source"] = "llm"
        return result

    scoped.provider = SimpleNamespace(generate=generate, generate_answer=answer)
    scoped.executor = SimpleNamespace(execute=execute)
    scoped.schema_retriever = SimpleNamespace(retrieve=retrieve, schema_for_fields=selected)
    start = perf_counter()
    try:
        response = scoped.run(question, conversation=conversation, field_selection=field_selection)
        turn.update(kind=response.kind, answer=response.answer, options=list(response.clarification_options))
    except (GuardrailError, ExecutionError, ProviderError, QueryPlanValidationError,
            SchemaRetrievalError) as exc:
        turn.update(kind="error", error=type(exc).__name__, answer=None, options=[])
        if isinstance(exc, GuardrailError):
            turn.update(guardrail="rejected", guardrail_code=exc.code)
        if isinstance(exc, ExecutionError):
            turn["execution"] = "failed"
    turn["elapsed_ms"] = round((perf_counter() - start) * 1000, 1)
    return turn


def follow_up_input(case, root):
    if root["kind"] != "clarification":
        return None
    follow = case["follow_up"]
    history = tuple(ConversationMessage(**m) for m in case.get("conversation", ()))
    target = follow.get("field_selection")
    if target and any(option["id"] == target for option in root["options"]):
        return case["question"], history, target
    history += (ConversationMessage("user", case["question"]),
                ConversationMessage("assistant", root["answer"]))
    return follow["user_reply"], history[-10:], None


def score_turn(turn, oracle, turn_id):
    expected = oracle["expected_kind"]
    turn["route_correct"] = turn["kind"] == expected
    turn["table_match"] = None
    if expected == "query":
        turn["table_match"] = (turn["kind"] == "query" and
                               compare_table(turn, oracle["expected_result"], ordered=turn_id in ORDERED))
        if turn_id == "Q58" and turn["table_match"]:
            # Group order is free, but each county's own rank order matters.
            expected = oracle["expected_result"]
            for county in {r[0] for r in expected["rows"]}:
                group = [row for row in turn["rows"] if county in row]
                expected_group = [row for row in expected["rows"] if row[0] == county]
                if not compare_table({"columns": turn["columns"], "rows": group},
                                     {"columns": expected["columns"], "rows": expected_group},
                                     ordered=True):
                    turn["table_match"] = False
                    break


def run_case(service, case):
    history = tuple(ConversationMessage(**m) for m in case.get("conversation", ()))
    root = record_turn(service, case["question"], history, None)
    score_turn(root, case, case["id"])
    record = {"id": case["id"], "expected": case["expected_kind"], "difficulty": case["difficulty"],
              "previously_seen": case.get("previously_seen", False), "root": root}
    if "follow_up" in case:
        args = follow_up_input(case, root)
        target = case["follow_up"].get("field_selection")
        record["target_button_offered"] = (any(o["id"] == target for o in root["options"])
                                           if target else None)
        record["follow"] = None
        if args:
            follow = record_turn(service, *args)
            score_turn(follow, case["follow_up"], case["id"] + "-follow")
            record["follow"] = follow
    return record


def run(output, workers):
    dataset = json.loads(BENCHMARK.read_text())
    with sqlite3.connect(DATABASE.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        metadata = dict(conn.execute("SELECT * FROM import_metadata"))
    if metadata["source_file_sha256"] != dataset["source_file_sha256"]:
        raise SystemExit("Source database differs from the frozen benchmark")
    base = _default_service()
    ready = base.readiness()
    if ready.status != "ready":
        raise SystemExit(f"Readiness failed before starting the pass: {ready.checks}")
    settings = base.provider.settings
    retriever = base.schema_retriever
    manifest = {
        "started_utc": datetime.now(timezone.utc).isoformat(), "workers": workers,
        "application_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "benchmark_version": dataset["dataset_version"], "benchmark_sha256": sha256(BENCHMARK.read_bytes()).hexdigest(),
        "manifest_sha256": sha256(DEFAULT_MANIFEST.read_bytes()).hexdigest(), "database_metadata": {
            k: metadata[k] for k in ("source_file_sha256", "transform_version") if k in metadata},
        "provider_settings": {k: getattr(settings, k) for k in (
            "provider", "model", "reasoning_effort", "temperature", "timeout_seconds", "max_retries",
            "repair_attempts", "guardrail_repair_attempts", "context_tokens",
            "max_output_tokens", "max_prompt_chars")},
        "embedding_model": getattr(retriever.embedding_provider, "model", None),
        "top_k": retriever.top_k, "rrf_k": retriever.rrf_k, "max_schema_chars": retriever.max_schema_chars,
        "confidence_threshold_exclusive": MIN_QUERY_CONFIDENCE,
    }
    output.mkdir(parents=True, exist_ok=False)
    (output / "config.json").write_text(json.dumps(manifest, indent=2) + "\n")
    # Each worker owns its SQLite FTS connection and provider. Each turn owns its trace.
    state = local()
    def worker(case):
        if not hasattr(state, "service"):
            state.service = _default_service()
        return run_case(state.service, case)

    with (output / "cases.jsonl").open("x") as journal, ThreadPoolExecutor(workers) as pool:
        jobs = [pool.submit(worker, case) for case in dataset["cases"]]
        for index, job in enumerate(as_completed(jobs), 1):
            record = job.result()
            journal.write(json.dumps(record, ensure_ascii=False) + "\n")
            journal.flush()
            print(f"{index}/{len(jobs)} {record['id']} {record['root']['kind']}", flush=True)
    report(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New directory for this single pass")
    parser.add_argument("--workers", type=int, default=3, choices=range(1, 9))
    args = parser.parse_args()
    run(args.output, args.workers)
