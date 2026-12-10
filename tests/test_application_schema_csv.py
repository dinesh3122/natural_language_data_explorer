import csv
from pathlib import Path

from hmda_explorer.schema import load_schema


ROOT = Path(__file__).resolve().parents[1]


def test_application_schema_csv_matches_the_queryable_catalog():
    catalog = load_schema(ROOT / "data" / "hmda_lar_dictionary_2024.json")
    with (ROOT / "data" / "application_schema.csv").open(
        newline="", encoding="utf-8"
    ) as handle:
        rows = list(csv.DictReader(handle))

    assert [row["name"] for row in rows] == list(catalog.queryable_columns)
    assert all(row["description"].strip() for row in rows)
    assert all(row["role"].strip() for row in rows)

    action = next(row for row in rows if row["name"] == "action_taken_label")
    assert action["query_value_type"] == "label"
    assert "Loan originated" in action["published_labels"]
    assert "action_taken" in action["source_field"]
