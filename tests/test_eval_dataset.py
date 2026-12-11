import json
from collections import Counter

from evals.verify import BENCHMARK
from hmda_explorer.schema import load_schema


def test_frozen_benchmark_contract():
    dataset = json.loads(BENCHMARK.read_text())
    cases = dataset["cases"]
    assert dataset["split"] == "test"
    assert len({c["id"] for c in cases}) == len(cases) == 80
    assert len({c["question"].strip().casefold() for c in cases}) == 80
    mix = Counter((c["expected_kind"], c["difficulty"]) for c in cases)
    assert mix == {(kind, level): n
                   for kind, counts in [("query", (20, 25, 15)), ("refusal", (3, 4, 3)),
                                        ("clarification", (3, 4, 3))]
                   for level, n in zip(("easy", "medium", "hard"), counts)}
    schema = set(load_schema().queryable_columns)
    covered = set()
    for case in cases:
        kind = case["expected_kind"]
        if kind != "query":
            assert case["must_execute"] is False and "oracle_sql" not in case
        if kind == "refusal":
            assert case["required_explanation"] and "follow_up" not in case
            continue
        oracle = case.get("follow_up", case)
        if kind == "clarification":
            assert case["clarify"] and oracle["user_reply"] and oracle["expected_kind"] == "query"
            if "field_selection" in oracle:
                assert oracle["field_selection"] in oracle["source_columns"]
        else:
            covered.update(oracle["source_columns"])
        assert set(oracle["source_columns"]) <= schema
        assert oracle["source_columns"] and oracle["oracle_sql"]
        assert isinstance(oracle["oracle_parameters"], dict)
        result = oracle["expected_result"]
        assert result["columns"]
        assert all(len(row) == len(result["columns"]) for row in result["rows"])
    assert len(covered) >= 0.7 * len(schema)
