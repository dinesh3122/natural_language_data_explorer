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
from typing import Any, Literal, Mapping

from .config import DEFAULT_MANIFEST
from .schema_prompt import COLUMN_UNITS, build_prompt_schema


APPLICATION_VIEW = "v_hmda_applications"
RAW_TABLE = "hmda_raw"
NORMALIZED_TABLE = "hmda_normalized"
INTERNAL_NORMALIZED_COLUMNS = {
    "_source_row_number",
    "_source_file_sha256",
    "_transform_version",
}

CompanionRole = Literal[
    "numeric_companion",
    "status_companion",
    "range_companion",
    "label_companion",
    "boolean_companion",
    "derived_lookup",
]
StatusSource = Literal[
    "value_status_fields",
    "identifier_status_fields",
    "boolean_status_fields",
]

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


@dataclass(frozen=True)
class CompanionColumn:
    """Manifest-derived definition shared by storage and prompt schemas."""

    name: str
    sql_type: str
    role: CompanionRole
    source_field: str | None = None
    status_sources: tuple[StatusSource, ...] = ()
    part: Literal["lower", "upper", "is_open_ended"] | None = None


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


def companion_columns(scope: Mapping[str, Any]) -> tuple[CompanionColumn, ...]:
    """Return typed companions in normalized-table order from manifest scope."""
    value_status = set(scope["value_status_fields"])
    identifier_status = set(scope["identifier_status_fields"])
    boolean_status = set(scope["boolean_status_fields"])
    status_groups = (
        ("value_status_fields", value_status),
        ("identifier_status_fields", identifier_status),
        ("boolean_status_fields", boolean_status),
    )
    status_fields = value_status | identifier_status
    columns: list[CompanionColumn] = []

    def add_status(name: str) -> None:
        sources = tuple(group for group, fields in status_groups if name in fields)
        columns.append(
            CompanionColumn(
                name=f"{name}_status",
                sql_type="TEXT",
                role="status_companion",
                source_field=name,
                status_sources=sources,
            )
        )

    for name in sorted(scope["numeric_value_fields"]):
        columns.append(
            CompanionColumn(
                name=f"{name}_numeric",
                sql_type="REAL",
                role="numeric_companion",
                source_field=name,
            )
        )
    for name in sorted(status_fields):
        add_status(name)
    for name in sorted(scope["range_fields"]):
        for part, sql_type in (
            ("lower", "REAL"),
            ("upper", "REAL"),
            ("is_open_ended", "INTEGER"),
        ):
            columns.append(
                CompanionColumn(
                    name=f"{name}_{part}",
                    sql_type=sql_type,
                    role="range_companion",
                    source_field=name,
                    part=part,
                )
            )
    for name in sorted(scope["code_label_fields"]):
        columns.append(
            CompanionColumn(
                name=f"{name}_label",
                sql_type="TEXT",
                role="label_companion",
                source_field=name,
            )
        )
    for name in sorted(boolean_status):
        columns.append(
            CompanionColumn(
                name=f"{name}_boolean",
                sql_type="INTEGER",
                role="boolean_companion",
                source_field=name,
            )
        )
        if name not in status_fields:
            add_status(name)
    columns.append(
        CompanionColumn(
            name="county_name",
            sql_type="TEXT",
            role="derived_lookup",
        )
    )
    return tuple(columns)


def expected_normalized_columns(manifest: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Return normalized table columns in the bootstrap's canonical order."""
    scope = manifest["companion_scope"]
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
    for column in companion_columns(scope):
        add(column.name, column.sql_type)
    return columns


def application_view_columns(manifest: Mapping[str, Any]) -> tuple[str, ...]:
    """Return derived and typed columns for the model-facing application view.

    Raw source values remain in ``hmda_raw`` and ``hmda_normalized`` for
    lineage and transformation, but are not exposed to generated SQL. Derived
    semantic fields and dataset-scope fields are safe exceptions because they
    are already application-facing representations.
    """
    source_fields = {field["normalized_name"] for field in manifest["fields"]}
    return tuple(
        name
        for name, _ in expected_normalized_columns(manifest)
        if name not in INTERNAL_NORMALIZED_COLUMNS
        and (
            name not in source_fields
            or name == "activity_year"
            or name.startswith("derived_")
        )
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
        self._companion_columns: tuple[CompanionColumn, ...] = companion_columns(
            self.scope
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
        return build_prompt_schema(
            fields=self.fields,
            companion_scope=self.scope,
            dataset_scope=self.manifest["scope"],
            companion_columns=self._companion_columns,
            queryable_columns=self.queryable_columns,
        )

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
