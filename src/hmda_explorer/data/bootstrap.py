"""Build the project-scoped HMDA SQLite database.

The bootstrap creates a lossless raw table, a normalized table using official
HMDA names, and one application-facing view. It is intentionally independent
of any LLM or UI code.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Iterable

from .transform import (
    CSV_TO_HMDA,
    county_name_for_code,
    transform_value,
)
from ..schema import (
    APPLICATION_VIEW,
    INTERNAL_NORMALIZED_COLUMNS,
    NORMALIZED_TABLE,
    RAW_TABLE,
    application_view_columns,
    expected_normalized_columns,
)


from ..config import DATA_DIR, PROJECT_ROOT


ROOT = PROJECT_ROOT
DEFAULT_INPUT = DATA_DIR / "county_06037-06083.csv"
DEFAULT_MANIFEST = DATA_DIR / "hmda_lar_dictionary_2024.json"
DEFAULT_OUTPUT = DATA_DIR / "hmda_2024.sqlite3"
TRANSFORM_VERSION = "1.0.0"


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(path: Path) -> dict[str, Any]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    required = {"scope", "fields", "companion_scope"}
    missing = required - set(manifest)
    if missing:
        raise ValueError(f"Dictionary manifest is missing keys: {sorted(missing)}")
    return manifest


def validate_input_headers(headers: list[str], manifest: dict[str, Any]) -> None:
    expected = [field["csv_name"] for field in manifest["fields"]]
    if headers != expected:
        missing = sorted(set(expected) - set(headers))
        extra = sorted(set(headers) - set(expected))
        raise ValueError(f"CSV schema mismatch; missing={missing}, extra={extra}")
    if not set(CSV_TO_HMDA) <= set(headers):
        raise ValueError("Configured CSV-to-HMDA aliases are not present in the input")


def create_raw_table(connection: sqlite3.Connection, headers: list[str]) -> None:
    definitions = [
        f"{quote_identifier('row_id')} INTEGER PRIMARY KEY",
        f"{quote_identifier('_source_row_number')} INTEGER NOT NULL",
        f"{quote_identifier('_source_file_sha256')} TEXT NOT NULL",
        f"{quote_identifier('_transform_version')} TEXT NOT NULL",
    ]
    definitions.extend(f"{quote_identifier(header)} TEXT" for header in headers)
    connection.execute(
        f"CREATE TABLE {quote_identifier(RAW_TABLE)} ({', '.join(definitions)})"
    )


def create_normalized_table(
    connection: sqlite3.Connection, manifest: dict[str, Any]
) -> list[str]:
    columns = expected_normalized_columns(manifest)
    definitions = [f"{quote_identifier(name)} {sql_type}" for name, sql_type in columns]
    connection.execute(
        f"CREATE TABLE {quote_identifier(NORMALIZED_TABLE)} ({', '.join(definitions)})"
    )
    return [name for name, _ in columns]


def create_metadata_tables(
    connection: sqlite3.Connection, manifest: dict[str, Any], source_hash: str
) -> None:
    connection.execute(
        "CREATE TABLE import_metadata (metadata_key TEXT PRIMARY KEY, metadata_value TEXT NOT NULL)"
    )
    metadata = {
        "source_file": manifest["scope"]["source_file"],
        "source_file_sha256": source_hash,
        "activity_year": str(manifest["scope"]["activity_year"]),
        "county_codes": json.dumps(
            [county["fips"] for county in manifest["scope"]["counties"]]
        ),
        "transform_version": TRANSFORM_VERSION,
        "manifest_version": manifest["manifest_version"],
    }
    connection.executemany(
        "INSERT INTO import_metadata(metadata_key, metadata_value) VALUES (?, ?)",
        metadata.items(),
    )

    connection.execute(
        """
        CREATE TABLE field_metadata (
            csv_name TEXT PRIMARY KEY,
            hmda_name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            description TEXT NOT NULL,
            semantic_type TEXT NOT NULL,
            metadata_json TEXT NOT NULL
        )
        """
    )
    connection.executemany(
        """
        INSERT INTO field_metadata(
            csv_name, hmda_name, normalized_name, description,
            semantic_type, metadata_json
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            (
                field["csv_name"],
                field["hmda_name"],
                field["normalized_name"],
                field["description"],
                field["recommended_semantic_type"],
                json.dumps(field, ensure_ascii=False),
            )
            for field in manifest["fields"]
        ],
    )


def _published_lookup(field: dict[str, Any]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for item in field.get("published_values", []):
        if item.get("raw") and item.get("label"):
            lookup[item["raw"]] = item["label"]
        if item.get("code") and item.get("label"):
            lookup[item["code"]] = item["label"]
    return lookup


def identifier_status(raw: str, field: dict[str, Any]) -> str:
    if raw == "":
        return "missing"
    if raw in _published_lookup(field):
        return "dictionary_value"
    return "valid"


def boolean_value(raw: str) -> tuple[int | None, str]:
    if raw == "":
        return None, "missing"
    if raw == "Yes":
        return 1, "yes"
    if raw == "No":
        return 0, "no"
    return None, "dictionary_value"


def normalized_row(
    row: dict[str, str],
    fields_by_csv_name: dict[str, dict[str, Any]],
    scope: dict[str, Any],
    source_row_number: int,
    source_hash: str,
) -> dict[str, Any]:
    numeric_fields = set(scope["numeric_value_fields"])
    status_fields = set(scope["value_status_fields"])
    range_fields = set(scope["range_fields"])
    label_fields = set(scope["code_label_fields"])
    boolean_fields = set(scope["boolean_status_fields"])
    identifier_status_fields = set(scope["identifier_status_fields"])

    output: dict[str, Any] = {
        "row_id": source_row_number,
        "_source_row_number": source_row_number,
        "_source_file_sha256": source_hash,
        "_transform_version": TRANSFORM_VERSION,
    }

    for csv_name, field in fields_by_csv_name.items():
        normalized_name = field["normalized_name"]
        raw = row[csv_name]
        output[normalized_name] = int(raw) if normalized_name == "activity_year" and raw else raw

        transformed = transform_value(
            raw,
            field,
            is_range_field=normalized_name in range_fields,
        )
        if normalized_name in numeric_fields:
            output[f"{normalized_name}_numeric"] = transformed.get("numeric")
        if normalized_name in status_fields:
            output[f"{normalized_name}_status"] = transformed.get("status")
        if normalized_name in range_fields:
            output[f"{normalized_name}_lower"] = transformed.get("lower")
            output[f"{normalized_name}_upper"] = transformed.get("upper")
            output[f"{normalized_name}_is_open_ended"] = (
                int(transformed["is_open_ended"])
                if transformed.get("is_open_ended") is not None
                else None
            )
        if normalized_name in label_fields:
            output[f"{normalized_name}_label"] = transformed.get("label")
        if normalized_name in boolean_fields:
            boolean, status = boolean_value(raw)
            output[f"{normalized_name}_boolean"] = boolean
            output[f"{normalized_name}_status"] = status
        if normalized_name in identifier_status_fields:
            output[f"{normalized_name}_status"] = identifier_status(raw, field)

    county_code = row["county_code"]
    county_name = county_name_for_code(county_code)
    if county_name is None:
        raise ValueError(f"Unsupported county code: {county_code!r}")
    output["county_name"] = county_name
    return output


def create_indexes_and_view(
    connection: sqlite3.Connection,
    manifest: dict[str, Any],
) -> None:
    for column in ("county_code", "action_taken", "loan_type", "loan_purpose"):
        index_name = f"idx_{NORMALIZED_TABLE}_{column.replace('-', '_')}"
        connection.execute(
            f"CREATE INDEX {quote_identifier(index_name)} "
            f"ON {quote_identifier(NORMALIZED_TABLE)} ({quote_identifier(column)})"
        )

    internal = INTERNAL_NORMALIZED_COLUMNS
    normalized_columns = [
        row[1]
        for row in connection.execute(
            f"PRAGMA table_info({quote_identifier(NORMALIZED_TABLE)})"
        )
        if row[1] not in internal
    ]
    application_columns = set(application_view_columns(manifest))
    columns = [column for column in normalized_columns if column in application_columns]
    select_list = ", ".join(quote_identifier(column) for column in columns)
    connection.execute(
        f"CREATE VIEW {quote_identifier(APPLICATION_VIEW)} AS "
        f"SELECT {select_list} FROM {quote_identifier(NORMALIZED_TABLE)}"
    )


def insert_rows(
    connection: sqlite3.Connection,
    input_path: Path,
    headers: list[str],
    manifest: dict[str, Any],
    source_hash: str,
    normalized_names: list[str],
) -> tuple[int, set[str]]:
    raw_columns = ["row_id", "_source_row_number", "_source_file_sha256", "_transform_version", *headers]
    raw_sql = (
        f"INSERT INTO {quote_identifier(RAW_TABLE)} "
        f"({', '.join(quote_identifier(column) for column in raw_columns)}) "
        f"VALUES ({', '.join('?' for _ in raw_columns)})"
    )
    normalized_sql = (
        f"INSERT INTO {quote_identifier(NORMALIZED_TABLE)} "
        f"({', '.join(quote_identifier(column) for column in normalized_names)}) "
        f"VALUES ({', '.join('?' for _ in normalized_names)})"
    )
    fields_by_csv_name = {field["csv_name"]: field for field in manifest["fields"]}
    county_codes: set[str] = set()
    row_count = 0
    with input_path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for source_row_number, row in enumerate(reader, start=1):
            if row["activity_year"] != "2024":
                raise ValueError(
                    f"Row {source_row_number} is outside activity year 2024: "
                    f"{row['activity_year']!r}"
                )
            county_codes.add(row["county_code"])
            raw_values = [
                source_row_number,
                source_row_number,
                source_hash,
                TRANSFORM_VERSION,
                *(row[header] for header in headers),
            ]
            connection.execute(raw_sql, raw_values)

            transformed = normalized_row(
                row,
                fields_by_csv_name,
                manifest["companion_scope"],
                source_row_number,
                source_hash,
            )
            connection.execute(
                normalized_sql,
                [transformed.get(column) for column in normalized_names],
            )
            row_count += 1
    return row_count, county_codes


def build_database(
    input_path: Path | str = DEFAULT_INPUT,
    manifest_path: Path | str = DEFAULT_MANIFEST,
    output_path: Path | str = DEFAULT_OUTPUT,
) -> dict[str, Any]:
    """Build a SQLite database atomically and return validation statistics."""
    input_path = Path(input_path)
    manifest_path = Path(manifest_path)
    output_path = Path(output_path)
    manifest = load_manifest(manifest_path)
    source_hash = sha256(input_path)

    with input_path.open(newline="", encoding="utf-8-sig") as handle:
        headers = next(csv.reader(handle))
    validate_input_headers(headers, manifest)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    connection: sqlite3.Connection | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f".{output_path.stem}.",
            suffix=".tmp.sqlite3",
            dir=output_path.parent,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)

        connection = sqlite3.connect(temporary_path)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA user_version = 1")
        create_raw_table(connection, headers)
        normalized_names = create_normalized_table(connection, manifest)
        create_metadata_tables(connection, manifest, source_hash)
        row_count, county_codes = insert_rows(
            connection,
            input_path,
            headers,
            manifest,
            source_hash,
            normalized_names,
        )
        create_indexes_and_view(connection, manifest)
        connection.commit()
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")
        connection.close()
        connection = None
        os.replace(temporary_path, output_path)
        temporary_path = None
    finally:
        if connection is not None:
            connection.rollback()
            connection.close()
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()

    return {
        "database": str(output_path),
        "row_count": row_count,
        "county_codes": sorted(county_codes),
        "source_file_sha256": source_hash,
        "transform_version": TRANSFORM_VERSION,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = build_database(args.input, args.manifest, args.output)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
