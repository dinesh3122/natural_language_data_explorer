"""Validate the HMDA SQLite database and produce a JSON data-quality report."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from ..schema import APPLICATION_VIEW, NORMALIZED_TABLE, RAW_TABLE, load_schema


from ..config import DATA_DIR


DEFAULT_DATABASE = DATA_DIR / "hmda_2024.sqlite3"
DEFAULT_MANIFEST = DATA_DIR / "hmda_lar_dictionary_2024.json"
DEFAULT_SOURCE = DATA_DIR / "county_06037-06083.csv"


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _check(report: dict[str, Any], name: str, passed: bool, details: Any) -> None:
    report["checks"].append({"name": name, "passed": bool(passed), "details": details})


def _metadata(connection: sqlite3.Connection) -> dict[str, str]:
    return dict(
        connection.execute(
            "SELECT metadata_key, metadata_value FROM import_metadata"
        ).fetchall()
    )


def _compare_raw_values(
    connection: sqlite3.Connection, source_path: Path, headers: list[str]
) -> tuple[bool, dict[str, Any]]:
    select_list = ", ".join(quote_identifier(header) for header in headers)
    cursor = connection.execute(
        f'SELECT {select_list} FROM {quote_identifier(RAW_TABLE)} ORDER BY "row_id"'
    )
    with source_path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for source_row_number, source_row in enumerate(reader, start=1):
            database_row = cursor.fetchone()
            if database_row is None:
                return False, {"reason": "database ended early", "row": source_row_number}
            expected = tuple(source_row[header] for header in headers)
            if tuple(database_row) != expected:
                return False, {"reason": "value mismatch", "row": source_row_number}
        if cursor.fetchone() is not None:
            return False, {"reason": "database contains extra rows"}
    return True, {"rows_compared": source_row_number if "source_row_number" in locals() else 0}


def validate_database(
    database_path: Path | str = DEFAULT_DATABASE,
    manifest_path: Path | str = DEFAULT_MANIFEST,
    source_path: Path | str | None = DEFAULT_SOURCE,
    *,
    compare_raw: bool = True,
    strict: bool = False,
) -> dict[str, Any]:
    """Return a machine-readable validation report without mutating the DB."""
    database_path = Path(database_path)
    manifest_path = Path(manifest_path)
    source_path = Path(source_path) if source_path is not None else None
    catalog = load_schema(manifest_path)
    report: dict[str, Any] = {
        "valid": False,
        "database": str(database_path),
        "checks": [],
        "warnings": [],
        "metrics": {"status_counts": {}, "unknown_labels": {}},
    }

    if not database_path.exists():
        _check(report, "database_exists", False, str(database_path))
        return report

    connection = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True)
    try:
        objects = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            )
        }
        required_objects = {
            RAW_TABLE,
            NORMALIZED_TABLE,
            APPLICATION_VIEW,
            "import_metadata",
            "field_metadata",
        }
        _check(
            report,
            "required_objects",
            required_objects <= objects,
            {"missing": sorted(required_objects - objects)},
        )

        try:
            catalog.validate_database_schema(connection)
            _check(report, "application_schema", True, {"columns": len(catalog.queryable_columns)})
        except Exception as exc:  # Convert contract errors into report data.
            _check(report, "application_schema", False, str(exc))

        counts = {
            table: connection.execute(
                f"SELECT COUNT(*) FROM {quote_identifier(table)}"
            ).fetchone()[0]
            for table in (RAW_TABLE, NORMALIZED_TABLE, APPLICATION_VIEW)
        }
        report["metrics"]["row_counts"] = counts
        report["metrics"]["row_count"] = counts[RAW_TABLE]
        _check(
            report,
            "row_counts_reconcile",
            len(set(counts.values())) == 1,
            counts,
        )

        expected_rows = None
        if source_path is not None and source_path.exists():
            with source_path.open(newline="", encoding="utf-8-sig") as handle:
                expected_rows = sum(1 for _ in handle) - 1
        else:
            expected_rows = catalog.manifest["scope"]["observed_row_count"]
        _check(
            report,
            "expected_row_count",
            counts[RAW_TABLE] == expected_rows,
            {"expected": expected_rows, "actual": counts[RAW_TABLE]},
        )

        years = {
            str(row[0]): row[1]
            for row in connection.execute(
                f"SELECT \"activity_year\", COUNT(*) FROM {quote_identifier(APPLICATION_VIEW)} "
                'GROUP BY "activity_year"'
            )
        }
        report["metrics"]["activity_year_counts"] = years
        _check(
            report,
            "activity_year_scope",
            set(years) == {"2024"},
            years,
        )

        county_counts = {
            f"{code}|{name}": count
            for code, name, count in connection.execute(
                f"SELECT \"county_code\", \"county_name\", COUNT(*) "
                f"FROM {quote_identifier(NORMALIZED_TABLE)} "
                'GROUP BY "county_code", "county_name"'
            )
        }
        report["metrics"]["county_counts"] = county_counts
        expected_counties = {
            f"{county['fips']}|{county['name']}"
            for county in catalog.manifest["scope"]["counties"]
        }
        _check(
            report,
            "county_scope",
            set(county_counts) == expected_counties,
            {"expected": sorted(expected_counties), "actual": sorted(county_counts)},
        )

        raw_columns = [
            row[1]
            for row in connection.execute(
                f"PRAGMA table_info({quote_identifier(RAW_TABLE)})"
            )
        ][4:]
        expected_raw_columns = [field.csv_name for field in catalog.fields]
        _check(
            report,
            "raw_headers_preserved",
            raw_columns == expected_raw_columns,
            {"expected_count": len(expected_raw_columns), "actual_count": len(raw_columns)},
        )

        metadata = _metadata(connection)
        source_hash_matches = True
        if source_path is not None and source_path.exists():
            source_hash_matches = metadata.get("source_file_sha256") == sha256(source_path)
        _check(
            report,
            "source_hash",
            source_hash_matches,
            {"recorded": metadata.get("source_file_sha256")},
        )

        if compare_raw and source_path is not None and source_path.exists():
            passed, details = _compare_raw_values(
                connection, source_path, expected_raw_columns
            )
            _check(report, "raw_values_preserved", passed, details)

        for field in catalog.scope["value_status_fields"]:
            rows = connection.execute(
                f'SELECT "{field}_status", COUNT(*) FROM {quote_identifier(NORMALIZED_TABLE)} '
                f'GROUP BY "{field}_status"'
            ).fetchall()
            report["metrics"]["status_counts"][field] = {
                str(status): count for status, count in rows if status is not None
            }

        for field in catalog.scope["code_label_fields"]:
            rows = connection.execute(
                f"""
                SELECT {quote_identifier(field)}, COUNT(*)
                FROM {quote_identifier(NORMALIZED_TABLE)}
                WHERE {quote_identifier(field)} IS NOT NULL
                  AND {quote_identifier(field)} != ''
                  AND {quote_identifier(field + '_label')} IS NULL
                GROUP BY {quote_identifier(field)}
                ORDER BY COUNT(*) DESC
                LIMIT 20
                """
            ).fetchall()
            if rows:
                unknown = {str(value): count for value, count in rows}
                report["metrics"]["unknown_labels"][field] = unknown
                report["warnings"].append(
                    {
                        "name": "unknown_published_code",
                        "field": field,
                        "values": unknown,
                    }
                )

        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        _check(report, "sqlite_integrity", integrity == "ok", integrity)
    finally:
        connection.close()

    report["valid"] = all(check["passed"] for check in report["checks"])
    if strict and report["warnings"]:
        report["valid"] = False
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument(
        "--skip-raw-compare",
        action="store_true",
        help="Skip the full row-by-row raw CSV comparison.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat unknown published codes as validation failures.",
    )
    args = parser.parse_args()
    report = validate_database(
        args.database,
        args.manifest,
        args.source,
        compare_raw=not args.skip_raw_compare,
        strict=args.strict,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(0 if report["valid"] else 1)


if __name__ == "__main__":
    main()
