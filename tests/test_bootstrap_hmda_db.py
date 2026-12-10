import csv
import json
import sqlite3
from pathlib import Path

import pytest

from hmda_explorer.data.bootstrap import build_database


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


def columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}


@pytest.fixture
def fixture_csv(tmp_path: Path) -> Path:
    path = tmp_path / "hmda_fixture.csv"
    write_fixture(
        path,
        [
            {
                "activity_year": "2024",
                "state_code": "CA",
                "county_code": "06037",
                "census_tract": "06037000000",
                "action_taken": "1",
                "loan_amount": "100000",
                "loan_to_value_ratio": "80",
                "interest_rate": "6.5",
                "debt_to_income_ratio": "50%-60%",
                "applicant_age": "35-44",
                "co-applicant_age": "8888",
                "applicant_age_above_62": "No",
                "co-applicant_age_above_62": "NA",
                "denial_reason-1": "10",
            },
            {
                "activity_year": "2024",
                "state_code": "CA",
                "county_code": "06083",
                "census_tract": "06083000000",
                "action_taken": "3",
                "loan_amount": "250000",
                "loan_to_value_ratio": "Exempt",
                "debt_to_income_ratio": "44",
                "applicant_age": "<25",
                "co-applicant_age": "25-34",
                "applicant_age_above_62": "NA",
                "co-applicant_age_above_62": "No",
            },
        ],
    )
    return path


def test_bootstrap_preserves_raw_values_and_builds_normalized_view(
    fixture_csv: Path, tmp_path: Path
):
    database_path = tmp_path / "hmda.sqlite3"
    result = build_database(fixture_csv, MANIFEST_PATH, database_path)

    assert result["row_count"] == 2
    assert result["county_codes"] == ["06037", "06083"]

    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM hmda_raw").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM hmda_normalized").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM v_hmda_applications").fetchone()[0] == 2

        raw_columns = columns(connection, "hmda_raw")
        normalized_columns = columns(connection, "hmda_normalized")
        view_columns = columns(connection, "v_hmda_applications")

        assert "loan_to_value_ratio" in raw_columns
        assert "applicant_age" in raw_columns
        assert "combined_loan_to_value_ratio" not in raw_columns
        assert "combined_loan_to_value_ratio_numeric" in normalized_columns
        assert "ageapplicant_lower" in normalized_columns
        assert "county_name" in normalized_columns
        assert "loan_to_value_ratio" not in view_columns
        assert "combined_loan_to_value_ratio_numeric" in view_columns
        assert "_source_file_sha256" not in view_columns

        raw = connection.execute(
            'SELECT "loan_to_value_ratio" FROM hmda_raw ORDER BY row_id'
        ).fetchall()
        assert raw == [("80",), ("Exempt",)]

        first = connection.execute(
            """
            SELECT county_name, combined_loan_to_value_ratio_numeric,
                   combined_loan_to_value_ratio_status,
                   debt_to_income_ratio_lower, debt_to_income_ratio_upper,
                   debt_to_income_ratio_is_open_ended, action_taken_label
            FROM v_hmda_applications
            ORDER BY row_id
            """
        ).fetchone()
        assert first == (
            "Los Angeles County",
            80.0,
            "numeric",
            50.0,
            60.0,
            0,
            "Loan originated",
        )

        second = connection.execute(
            """
            SELECT county_name, combined_loan_to_value_ratio_numeric,
                   combined_loan_to_value_ratio_status, ageapplicant_upper
            FROM v_hmda_applications
            ORDER BY row_id DESC
            """
        ).fetchone()
        assert second == ("Santa Barbara County", None, "exempt", 25.0)


def test_bootstrap_is_repeatable(fixture_csv: Path, tmp_path: Path):
    database_path = tmp_path / "hmda.sqlite3"
    first = build_database(fixture_csv, MANIFEST_PATH, database_path)
    second = build_database(fixture_csv, MANIFEST_PATH, database_path)

    assert first["row_count"] == second["row_count"] == 2
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM hmda_raw").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM hmda_normalized").fetchone()[0] == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"activity_year": "2023", "county_code": "06037"},
        {"activity_year": "2024", "county_code": "06001"},
    ],
)
def test_bootstrap_rejects_out_of_scope_rows(
    tmp_path: Path, overrides: dict[str, str]
):
    fixture = tmp_path / "invalid.csv"
    write_fixture(fixture, [overrides])
    with pytest.raises(ValueError):
        build_database(fixture, MANIFEST_PATH, tmp_path / "invalid.sqlite3")
