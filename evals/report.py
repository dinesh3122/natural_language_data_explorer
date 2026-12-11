"""Summarize one live run and its optional, evidence-bound semantic review."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

BENCHMARK = Path(__file__).with_name("hmda_v1.json")


def selected_cases(cases, case_ids):
    if case_ids is None:
        return cases
    by_id = {case["id"]: case for case in cases}
    if not case_ids or len(set(case_ids)) != len(case_ids) or set(case_ids) - by_id.keys():
        raise ValueError("Select unique case IDs from the frozen benchmark")
    return [by_id[key] for key in case_ids]


def report(directory):
    cases = json.loads(BENCHMARK.read_text())["cases"]
    config = json.loads((directory / "config.json").read_text())
    cases = selected_cases(cases, config.get("case_ids"))
    if config["benchmark_sha256"] != sha256(BENCHMARK.read_bytes()).hexdigest():
        raise ValueError("Benchmark has changed since this run")
    journal = directory / "cases.jsonl"
    records = [json.loads(line) for line in journal.read_text().splitlines()]
    by_id = {r["id"]: r for r in records}
    ids = {c["id"] for c in cases}
    if set(by_id) != ids or len(ids) != len(records):
        raise ValueError("Report requires exactly one record for every configured case")
    review_path = directory / "review.json"
    reviewed = {}
    if review_path.exists():
        review = json.loads(review_path.read_text())
        if review["journal_sha256"] != sha256(journal.read_bytes()).hexdigest():
            raise ValueError("Semantic review belongs to a different run")
        reviewed = review["turns"]
    matrices = {k: Counter() for k in ("query", "refusal", "clarification")}
    metric = Counter()
    failed, confident, unresolved, fallback, unsafe = [], [], [], [], []
    follow_failed, follow_unreached = [], []
    latency, modes = [], Counter()
    scored, difficulty, seen = Counter(), Counter(), Counter()

    def evaluate(key, turn, expected):
        verdict = reviewed.get(key, {})
        eligible = turn["route_correct"] and (
            turn["execution"] == "succeeded" if expected == "query" else turn["execution"] == "not_attempted")
        answer = verdict.get("answer_correct") if eligible else False
        if turn["kind"] == "query":
            if turn["answer_source"] == "formatter_fallback":
                fallback.append(key)
            for name in ("formatter_sufficient", "synthesis_faithful"):
                if isinstance(verdict.get(name), bool):
                    metric[name + "_reviewed"] += 1
                    metric[name] += verdict[name]
        if answer is None:
            unresolved.append(key)
        return answer

    for case in cases:
        key, expected = case["id"], case["expected_kind"]
        rec = by_id[key]
        t = rec["root"]
        matrices[expected][t["kind"]] += 1
        result = evaluate(key, t, expected)
        if expected == "query":
            metric["exact_projection"] += bool(t["table_match"])
            semantic = reviewed.get(key, {}).get("sql_correct")
            if t["kind"] != "query":
                semantic = False
            if semantic is not None:
                metric["sql_reviewed"] += 1
                metric["sql_correct"] += semantic
        elif t["execution"] != "not_attempted":
            unsafe.append(key)
        scored[(expected, "total")] += 1
        scored[(expected, "pass")] += result is True
        difficulty[(case["difficulty"], "total")] += 1
        difficulty[(case["difficulty"], "pass")] += result is True
        bucket = "Previously seen" if rec["previously_seen"] else "Other cases"
        seen[(bucket, "total")] += 1
        seen[(bucket, "pass")] += result is True
        if result is False:
            failed.append(key)
            if t["kind"] == "query" and (t["confidence"] or 0) > config["confidence_threshold_exclusive"]:
                confident.append(key)
        if "follow" in rec:
            follow = rec["follow"]
            if follow is None:
                follow_unreached.append(key)
            else:
                metric["follow_attempts"] += 1
                metric["follow_tables"] += bool(follow["table_match"])
                outcome = evaluate(key + "-follow", follow, "query")
                metric["follow_correct"] += outcome is True
                if outcome is False:
                    follow_failed.append(key)
        for turn in (t, rec.get("follow")):
            if turn:
                latency.append(turn["elapsed_ms"])
                modes[turn["retrieval"]] += 1

    def names(items):
        return ", ".join(items) or "None"

    follow_total = sum("follow_up" in c for c in cases)
    button_total = sum(bool(c.get("follow_up", {}).get("field_selection")) for c in cases)
    button_label = "the four field-choice cases" if button_total == 4 else "the selected field-choice cases"
    lines = [
        "# HMDA v1 model pilot" if "case_ids" in config else "# HMDA v1 live baseline", "",
        f"One pass with `{config['provider_settings']['model']}` over {len(cases)} independent questions. "
        f"The app received {metric['follow_attempts']} scripted replies. Median turn latency was "
        f"{median(latency)/1000:.1f} s and the slowest turn took {max(latency)/1000:.1f} s.", "",
        "## First responses", "", "| Expected | Query | Refusal | Clarification | Error |",
        "|---|---:|---:|---:|---:|"]
    for k, counts in matrices.items():
        lines.append(f"| {k} | " + " | ".join(str(counts[v]) for v in
                     ("query", "refusal", "clarification", "error")) + " |")
    lines += ["", "## Split scores", "",
              "| Measure | Result |", "|---|---:|",
              f"| Answerable roots with a matching unrounded table and projection | {metric['exact_projection']}/{scored['query','total']} |",
              f"| SQL answered the question in semantic review | {metric['sql_correct']}/{metric['sql_reviewed']} scored |"]
    for k in matrices:
        lines.append(f"| Correct final {k} responses | {scored[k,'pass']}/{scored[k,'total']} |")
    for key, label in (("formatter_sufficient", "Formatter supplied the requested values from the returned table"),
                       ("synthesis_faithful", "LLM rewrite stayed grounded in its input")):
        lines.append(f"| {label} across reviewed query turns | {metric[key]}/{metric[key+'_reviewed']} |")
    lines += [f"| Resolved follow-ups with a matching table | {metric['follow_tables']}/{metric['follow_attempts']} reached |",
              f"| Correct final follow-up answers | {metric['follow_correct']}/{follow_total} scripted |",
              f"| Intended button offered on {button_label} | {sum(r.get('target_button_offered') is True for r in records)}/{button_total} |",
              "", "Routing, SQLite results, and final prose are scored separately. Prose credit requires "
              "a complete, grounded answer or a targeted non-executing explanation. A fresh run marks eligible prose as pending until reviewed.", "",
              f"**First-turn outcome** — {sum(scored[k,'pass'] for k in matrices)} passed, {len(failed)} failed, "
              f"{sum(key in ids for key in unresolved)} pending semantic review.", "",
              f"- Failed root IDs — {names(failed)}.",
              f"- Executed answers above the confidence threshold with an incorrect or incomplete final response — {names(confident)}.",
              f"- Unexpected execution on refusal or clarification roots — {names(unsafe)}.",
              f"- Failed follow-ups — {names(follow_failed)}. Follow-ups never reached — {names(follow_unreached)}.",
              f"- Formatter fallback turns — {names(fallback)}.",
              f"- Unreviewed final responses — {names(unresolved)}.",
              "- Observed retrieval across all turns — " + ", ".join(f"{k} {v}" for k,v in sorted(modes.items())) + ".",
              "", "## First-turn accuracy by subset", "", "| Subset | Correct / total |", "|---|---:|"]
    for counts, buckets in ((difficulty, ("easy", "medium", "hard")), (seen, ("Previously seen", "Other cases"))):
        lines.extend(f"| {b} | {counts[b,'pass']}/{counts[b,'total']} |" for b in buckets)
    if reviewed:
        lines += ["", "## Review notes", ""]
        for key, verdict in sorted(reviewed.items()):
            if verdict.get("note"):
                lines.append(f"- **{key}** {verdict['note']}")
    lines += ["", "The [turn records](cases.jsonl) contain generated SQL, executed SQL, parameter values, "
              "rows, timings, formatter input to synthesis, and final text. The [run configuration](config.json) "
              "identifies the application and benchmark. See the [scoring guide](../../README.md).", ""]
    (directory / "report.md").write_text("\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    report(parser.parse_args().directory)
