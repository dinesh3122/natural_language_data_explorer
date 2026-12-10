import csv
import json
import sqlite3
from pathlib import Path

from hmda_explorer.data.bootstrap import build_database
from hmda_explorer.data.validation import validate_database


ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "data" / "hmda_lar_dictionary_2024.json"
MANIFEST = json.loads(MANIFEST_PATH.read_text())
CSV_FIELDS = [field["csv_name"] for field in MANIFEST["fields"]]


def write_fixture(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for overrides in rows:
            row = {field: "" for field in CSV_FIELDS}
            row.update(overrides)
            writer.writerow(row)


def test_validator_reports_valid_database_and_quality_metrics(tmp_path: Path):
    source = tmp_path / "fixture.csv"
    database = tmp_path / "fixture.sqlite3"
    write_fixture(
        source,
        [
            {
                "activity_year": "2024",
                "state_code": "CA",
                "county_code": "06037",
                "loan_to_value_ratio": "80",
                "action_taken": "1",
            },
            {
                "activity_year": "2024",
                "state_code": "CA",
                "county_code": "06083",
                "loan_to_value_ratio": "Exempt",
                "action_taken": "3",
            },
        ],
    )
    build_database(source, MANIFEST_PATH, database)

    report = validate_database(database, MANIFEST_PATH, source, compare_raw=True)

    assert report["valid"] is True
    assert all(check["passed"] for check in report["checks"])
    assert report["metrics"]["row_count"] == 2
    assert report["metrics"]["county_counts"] == {
        "06037|Los Angeles County": 1,
        "06083|Santa Barbara County": 1,
    }
    assert report["metrics"]["status_counts"]["combined_loan_to_value_ratio"]["numeric"] == 1
    assert report["metrics"]["status_counts"]["combined_loan_to_value_ratio"]["exempt"] == 1


def test_validator_detects_raw_value_drift(tmp_path: Path):
    source = tmp_path / "fixture.csv"
    database = tmp_path / "fixture.sqlite3"
    write_fixture(
        source,
        [
            {
                "activity_year": "2024",
                "state_code": "CA",
                "county_code": "06037",
                "loan_to_value_ratio": "80",
            }
        ],
    )
    build_database(source, MANIFEST_PATH, database)
    with sqlite3.connect(database) as connection:
        connection.execute(
            'UPDATE hmda_raw SET "loan_to_value_ratio" = ? WHERE row_id = 1',
            ("81",),
        )
        connection.commit()

    report = validate_database(database, MANIFEST_PATH, source, compare_raw=True)

    assert report["valid"] is False
    raw_check = next(check for check in report["checks"] if check["name"] == "raw_values_preserved")
    assert raw_check["passed"] is False
