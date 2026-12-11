"""Replay the frozen reference answers on the local HMDA snapshot."""

import argparse
import json
import math
import sqlite3
from pathlib import Path


HERE = Path(__file__).resolve().parent
BENCHMARK = HERE / "hmda_v1.json"
DATABASE = HERE.parent / "data" / "hmda_2024.sqlite3"


def read_oracles(dataset, database):
    connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True,
                                 cached_statements=0)
    try:
        metadata = dict(connection.execute("SELECT * FROM import_metadata"))
        if metadata["source_file_sha256"] != dataset["source_file_sha256"]:
            raise ValueError("The local import and benchmark use different source snapshots")
        view = dataset["application_view"]
        columns = {r[0] for r in connection.execute(
            "SELECT name FROM pragma_table_info(?)", (view,)
        )}
        used = set()

        def track(action, table, column, db, source):
            if action == sqlite3.SQLITE_READ and table == view and column in columns:
                used.add(column)
            return sqlite3.SQLITE_OK

        connection.set_authorizer(track)
        for case in dataset["cases"]:
            oracle = case.get("follow_up", case)
            if "oracle_sql" not in oracle:
                continue
            used.clear()
            try:
                cursor = connection.execute(oracle["oracle_sql"], oracle["oracle_parameters"])
                result = {"columns": [c[0] for c in cursor.description],
                          "rows": [list(row) for row in cursor]}
            except sqlite3.Error as error:
                raise ValueError(f"{case['id']} reference query failed") from error
            yield case["id"], sorted(used), result
    finally:
        connection.close()


def same_value(actual, expected):
    if isinstance(expected, float) and isinstance(actual, (float, int)):
        return math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-8)
    return actual == expected


def verify(dataset, database):
    by_id = {case["id"]: case for case in dataset["cases"]}
    checked = 0
    covered = set()
    for case_id, columns, result in read_oracles(dataset, database):
        case = by_id[case_id]
        oracle = case.get("follow_up", case)
        expected = oracle["expected_result"]
        if (columns != oracle["source_columns"] or result["columns"] != expected["columns"]
                or len(result["rows"]) != len(expected["rows"])
                or not all(same_value(a, e) for row, gold in zip(result["rows"], expected["rows"])
                           for a, e in zip(row, gold, strict=True))):
            raise ValueError(f"{case_id} differs from the frozen oracle")
        if case["expected_kind"] == "query":
            covered.update(columns)
        checked += 1
    print(f"Verified {checked} reference results; {len(covered)} distinct positive-case columns.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    args = parser.parse_args()
    verify(json.loads(BENCHMARK.read_text()), args.database)
