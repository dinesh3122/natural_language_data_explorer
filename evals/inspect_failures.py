"""Inspect preflight routing and lexical schema retrieval for the frozen cases."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hmda_explorer.query.preflight import PreflightChecker
from hmda_explorer.query.schema_retrieval import SchemaRetriever
from hmda_explorer.schema import load_schema


def inspect(cases):
    catalog = load_schema()
    checker = PreflightChecker(catalog)
    retriever = SchemaRetriever(catalog)
    mismatches, missing_fields, missing_buttons, missing_after_selection = {}, {}, {}, {}
    for case in cases:
        case_id, kind = case["id"], case["expected_kind"]
        preflight = checker.check(case["question"])
        if preflight.decision != "proceed" and preflight.decision != kind:
            mismatches[case_id] = {"expected": kind, "actual": preflight.decision,
                                   "reasons": preflight.reason_codes}
        history = [m["content"] for m in case.get("conversation", []) if m["role"] == "user"]
        retrieval = retriever.retrieve("\n".join([case["question"], *history]))
        if kind == "query":
            omitted = set(case["source_columns"]) - {f["name"] for f in retrieval.schema}
            if omitted:
                missing_fields[case_id] = sorted(omitted)
        target = case.get("follow_up", {}).get("field_selection")
        if target and target not in {o.id for o in retrieval.clarification_options}:
            missing_buttons[case_id] = target
        if target:
            resumed_fields = {f["name"] for f in retriever.schema_for_fields((target,))}
            omitted = set(case["follow_up"]["source_columns"]) - resumed_fields
            if omitted:
                missing_after_selection[case_id] = sorted(omitted)
    return {"preflight_mismatches": mismatches, "lexical_oracle_fields_missing": missing_fields,
            "lexical_target_buttons_missing": missing_buttons,
            "oracle_fields_missing_after_selection": missing_after_selection}


if __name__ == "__main__":
    path = Path(__file__).with_name("hmda_v1.json")
    print(json.dumps(inspect(json.loads(path.read_text())["cases"]), indent=2))
