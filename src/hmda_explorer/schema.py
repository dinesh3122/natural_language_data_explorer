"""Application-facing schema contract for the HMDA SQLite database.

The JSON dictionary is the semantic source of truth. This module turns it into
an application-friendly catalog and validates that the SQLite view matches the
catalog before query-generation or guardrail code uses it.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


from .config import DEFAULT_MANIFEST
APPLICATION_VIEW = "v_hmda_applications"
RAW_TABLE = "hmda_raw"
NORMALIZED_TABLE = "hmda_normalized"
INTERNAL_NORMALIZED_COLUMNS = {
    "_source_row_number",
    "_source_file_sha256",
    "_transform_version",
}


class SchemaError(ValueError):
    """Raised when the manifest or SQLite schema violates the contract."""


@dataclass(frozen=True)
class FieldMetadata:
    csv_name: str
    hmda_name: str
    normalized_name: str
    description: str
    semantic_type: str
    published_value_mode: str
    published_values: tuple[Mapping[str, Any], ...]
    normalization: Mapping[str, Any]

    @property
    def labels(self) -> Mapping[str, str]:
        labels: dict[str, str] = {}
        for value in self.published_values:
            label = value.get("label")
            if not label:
                continue
            if value.get("raw"):
                labels[str(value["raw"])] = str(label)
            if value.get("code"):
                labels[str(value["code"])] = str(label)
        return labels


def _scope_fields(scope: Mapping[str, Any]) -> set[str]:
    return (
        set(scope["numeric_value_fields"])
        | set(scope["value_status_fields"])
        | set(scope["range_fields"])
        | set(scope["code_label_fields"])
        | set(scope["boolean_status_fields"])
        | set(scope["identifier_status_fields"])
        | set(scope["lookup_fields"])
    )


def expected_normalized_columns(manifest: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Return normalized table columns in the bootstrap's canonical order."""
    scope = manifest["companion_scope"]
    numeric_fields = set(scope["numeric_value_fields"])
    status_fields = set(scope["value_status_fields"])
    range_fields = set(scope["range_fields"])
    label_fields = set(scope["code_label_fields"])
    boolean_fields = set(scope["boolean_status_fields"])
    identifier_status_fields = set(scope["identifier_status_fields"])

    columns: list[tuple[str, str]] = [
        ("row_id", "INTEGER PRIMARY KEY"),
        ("_source_row_number", "INTEGER NOT NULL"),
        ("_source_file_sha256", "TEXT NOT NULL"),
        ("_transform_version", "TEXT NOT NULL"),
    ]
    used = {name for name, _ in columns}

    def add(name: str, sql_type: str) -> None:
        if name not in used:
            columns.append((name, sql_type))
            used.add(name)

    for field in manifest["fields"]:
        name = field["normalized_name"]
        add(name, "INTEGER" if name == "activity_year" else "TEXT")
    for name in sorted(numeric_fields):
        add(f"{name}_numeric", "REAL")
    for name in sorted(status_fields | identifier_status_fields):
        add(f"{name}_status", "TEXT")
    for name in sorted(range_fields):
        add(f"{name}_lower", "REAL")
        add(f"{name}_upper", "REAL")
        add(f"{name}_is_open_ended", "INTEGER")
    for name in sorted(label_fields):
        add(f"{name}_label", "TEXT")
    for name in sorted(boolean_fields):
        add(f"{name}_boolean", "INTEGER")
        add(f"{name}_status", "TEXT")
    add("county_name", "TEXT")
    return columns


def application_view_columns(manifest: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the safe model-facing columns for the curated application view."""
    hidden_coded_fields = set(manifest["companion_scope"]["code_label_fields"])
    return tuple(
        name
        for name, _ in expected_normalized_columns(manifest)
        if name not in INTERNAL_NORMALIZED_COLUMNS
        and name not in hidden_coded_fields
    )


class SchemaCatalog:
    """Validated semantic catalog derived from the dictionary manifest."""

    def __init__(self, manifest: Mapping[str, Any]):
        required = {"manifest_version", "scope", "fields", "companion_scope"}
        missing = required - set(manifest)
        if missing:
            raise SchemaError(f"Manifest is missing keys: {sorted(missing)}")

        self.manifest = dict(manifest)
        self._validate_dictionary_metadata(self.manifest)
        self.scope = self.manifest["companion_scope"]
        self.fields = tuple(
            FieldMetadata(
                csv_name=field["csv_name"],
                hmda_name=field["hmda_name"],
                normalized_name=field["normalized_name"],
                description=field["description"],
                semantic_type=field["recommended_semantic_type"],
                published_value_mode=field["published_value_mode"],
                published_values=tuple(field.get("published_values", [])),
                normalization=field.get("normalization", {}),
            )
            for field in self.manifest["fields"]
        )
        self._by_name: dict[str, FieldMetadata] = {}
        for field in self.fields:
            for name in {field.csv_name, field.hmda_name, field.normalized_name}:
                previous = self._by_name.get(name)
                if previous is not None and previous != field:
                    raise SchemaError(f"Duplicate schema name: {name}")
                self._by_name[name] = field

        normalized_names = [field.normalized_name for field in self.fields]
        if len(normalized_names) != len(set(normalized_names)):
            raise SchemaError("Duplicate normalized HMDA field names")
        documented_names = set(normalized_names)
        unknown_scope = _scope_fields(self.scope) - documented_names
        if unknown_scope:
            raise SchemaError(
                f"Companion scope references undocumented fields: {sorted(unknown_scope)}"
            )

    @staticmethod
    def _validate_dictionary_metadata(manifest: Mapping[str, Any]) -> None:
        """Require descriptions and labels before metadata can enter the app."""
        for field in manifest["fields"]:
            name = field.get("normalized_name") or field.get("hmda_name")
            description = field.get("description")
            if not isinstance(description, str) or not description.strip():
                raise SchemaError(f"Dictionary field is missing a description: {name}")

            semantic_type = str(field.get("recommended_semantic_type", "")).casefold()
            published_mode = str(field.get("published_value_mode", "")).casefold()
            if (
                semantic_type not in {"coded_categorical", "categorical", "age_bin_or_sentinel"}
                and published_mode != "enumerated"
            ):
                continue
            values = field.get("published_values")
            if not isinstance(values, list) or not values:
                raise SchemaError(
                    f"Categorical dictionary field is missing labels: {name}"
                )
            if any(
                not isinstance(value, Mapping)
                or not isinstance(value.get("label"), str)
                or not value["label"].strip()
                for value in values
            ):
                raise SchemaError(
                    f"Categorical dictionary field has an unlabeled value: {name}"
                )

    def field(self, name: str) -> FieldMetadata:
        try:
            return self._by_name[name]
        except KeyError as exc:
            raise KeyError(f"Unknown HMDA field: {name}") from exc

    @property
    def normalized_columns(self) -> tuple[str, ...]:
        return tuple(name for name, _ in expected_normalized_columns(self.manifest))

    @property
    def queryable_columns(self) -> tuple[str, ...]:
        return application_view_columns(self.manifest)

    def prompt_schema(self) -> list[dict[str, Any]]:
        """Return metadata for every curated column in the application view."""
        metadata: dict[str, dict[str, Any]] = {
            field.normalized_name: {
                "name": field.normalized_name,
                "description": field.description,
                "semantic_type": field.semantic_type,
                "published_value_mode": field.published_value_mode,
                "published_values": list(field.published_values),
                "role": "source_semantic_field",
                "query_value_type": (
                    "label"
                    if field.semantic_type == "coded_categorical"
                    else "source_value"
                ),
            }
            for field in self.fields
        }
        for field in self.fields:
            if field.semantic_type == "coded_categorical":
                metadata[field.normalized_name]["query_guidance"] = (
                    "Values are human-readable HMDA labels; compare with a named parameter."
                )
        for field in self.scope["numeric_value_fields"]:
            metadata[f"{field}_numeric"] = {
                "name": f"{field}_numeric",
                "description": f"Nullable numeric interpretation of {field}; use only with its status semantics.",
                "semantic_type": "numeric_companion",
                "role": "numeric_companion",
            }
        for field in set(self.scope["value_status_fields"]) | set(
            self.scope["identifier_status_fields"]
        ):
            metadata[f"{field}_status"] = {
                "name": f"{field}_status",
                "description": f"Field-specific parsing/status result for {field}; consult the HMDA dictionary.",
                "semantic_type": "status_companion",
                "role": "status_companion",
            }
        for field in self.scope["range_fields"]:
            for suffix, description in (
                ("lower", "Lower bound of the published value or range."),
                ("upper", "Upper bound of the published value or range."),
                ("is_open_ended", "Whether the published range is open-ended."),
            ):
                name = f"{field}_{suffix}"
                metadata[name] = {
                    "name": name,
                    "description": f"{description} Source field: {field}.",
                    "semantic_type": "range_companion",
                    "role": "range_companion",
                }
        for field in self.scope["code_label_fields"]:
            name = f"{field}_label"
            source_field = self.field(field)
            metadata[name] = {
                "name": name,
                "description": f"HMDA dictionary label decoded from {field}.",
                "semantic_type": "label_companion",
                "role": "label_companion",
                "published_value_mode": source_field.published_value_mode,
                "published_values": list(source_field.published_values),
                "query_value_type": "label",
                "query_guidance": (
                    f"Use this human-readable label companion instead of the raw coded field {field}."
                ),
            }
        for field in self.scope["boolean_status_fields"]:
            name = f"{field}_boolean"
            metadata[name] = {
                "name": name,
                "description": f"Nullable boolean interpretation of {field}.",
                "semantic_type": "boolean_companion",
                "role": "boolean_companion",
            }
            status_name = f"{field}_status"
            metadata[status_name] = {
                "name": status_name,
                "description": f"Parsing/status result for boolean field {field}.",
                "semantic_type": "status_companion",
                "role": "status_companion",
            }
        metadata["row_id"] = {
            "name": "row_id",
            "description": "Stable source-row identifier for the dataset.",
            "semantic_type": "identifier",
            "role": "identifier",
        }
        metadata["county_name"] = {
            "name": "county_name",
            "description": "Dataset-scoped county label derived from county_code.",
            "semantic_type": "categorical",
            "role": "derived_lookup",
            "query_value_type": "label",
            "query_guidance": "Use the county name rather than the FIPS code for user-facing filters.",
            "published_values": [
                {"raw": county["name"], "code": county["fips"], "label": county["name"]}
                for county in self.manifest["scope"].get("counties", ())
            ],
        }
        return [metadata[name] for name in self.queryable_columns]

    def validate_database_schema(self, connection: sqlite3.Connection) -> None:
        objects = connection.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type IN ('table', 'view')
            """
        ).fetchall()
        names = {row[0] for row in objects}
        if APPLICATION_VIEW not in names:
            raise SchemaError(f"Missing application view: {APPLICATION_VIEW}")

        actual = {
            row[1]
            for row in connection.execute(
                f'PRAGMA table_info("{APPLICATION_VIEW}")'
            ).fetchall()
        }
        expected = set(self.queryable_columns)
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        if missing or extra:
            raise SchemaError(
                f"Application view schema mismatch; missing={missing}, extra={extra}"
            )

        raw_aliases = {
            field.csv_name
            for field in self.fields
            if field.csv_name != field.normalized_name
        }
        leaked = sorted(raw_aliases & actual)
        if leaked:
            raise SchemaError(f"Raw CSV aliases leaked into application view: {leaked}")


def load_schema(manifest_path: Path | str = DEFAULT_MANIFEST) -> SchemaCatalog:
    path = Path(manifest_path)
    return SchemaCatalog(json.loads(path.read_text(encoding="utf-8")))


def validate_database_schema(
    connection: sqlite3.Connection,
    manifest_path: Path | str = DEFAULT_MANIFEST,
) -> None:
    load_schema(manifest_path).validate_database_schema(connection)
