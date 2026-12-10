"""Export the model-facing application schema as a CSV for evaluation work."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Mapping

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from hmda_explorer.config import DATA_DIR, DEFAULT_MANIFEST
from hmda_explorer.schema import SchemaCatalog, load_schema


DEFAULT_OUTPUT = DATA_DIR / "application_schema.csv"
FIELD_SUFFIXES = (
    "_numeric",
    "_status",
    "_lower",
    "_upper",
    "_is_open_ended",
    "_label",
    "_boolean",
)

CSV_COLUMNS = (
    "name",
    "hmda_name",
    "source_csv_name",
    "description",
    "semantic_type",
    "role",
    "query_value_type",
    "published_value_mode",
    "published_labels",
    "published_values_json",
    "source_field",
    "companion_fields",
    "query_guidance",
)


def _base_field_name(name: str) -> str:
    for suffix in FIELD_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _companion_map(catalog: SchemaCatalog) -> dict[str, tuple[str, ...]]:
    queryable = set(catalog.queryable_columns)
    scope = catalog.manifest["companion_scope"]
    companion_names: dict[str, set[str]] = {}

    def add(source: str, companion: str) -> None:
        if source in queryable and companion in queryable:
            companion_names.setdefault(source, set()).add(companion)

    for source in scope["numeric_value_fields"]:
        add(source, f"{source}_numeric")
    for source in set(scope["value_status_fields"]) | set(
        scope["identifier_status_fields"]
    ):
        add(source, f"{source}_status")
    for source in scope["range_fields"]:
        for suffix in ("lower", "upper", "is_open_ended"):
            add(source, f"{source}_{suffix}")
    for source in scope["code_label_fields"]:
        add(source, f"{source}_label")
    for source in scope["boolean_status_fields"]:
        add(source, f"{source}_boolean")
        add(source, f"{source}_status")

    result: dict[str, tuple[str, ...]] = {}
    for field in catalog.queryable_columns:
        base = _base_field_name(field)
        result[field] = tuple(sorted(companion_names.get(base, ())))
    return result


def _source_metadata(catalog: SchemaCatalog) -> dict[str, Any]:
    return {field.normalized_name: field for field in catalog.fields}


def export_application_schema(
    output_path: Path | str = DEFAULT_OUTPUT,
    manifest_path: Path | str = DEFAULT_MANIFEST,
) -> Path:
    """Write one row for every column exposed to generated SQL."""
    catalog = load_schema(manifest_path)
    source_metadata = _source_metadata(catalog)
    companions = _companion_map(catalog)
    prompt_fields = catalog.prompt_schema()
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=CSV_COLUMNS,
            lineterminator="\n",
        )
        writer.writeheader()
        for field in prompt_fields:
            name = str(field["name"])
            source_name = _base_field_name(name)
            source = source_metadata.get(source_name)
            published_values = field.get("published_values", ())
            labels = [
                str(value["label"])
                for value in published_values
                if isinstance(value, Mapping)
                and isinstance(value.get("label"), str)
                and value["label"].strip()
            ]
            writer.writerow(
                {
                    "name": name,
                    "hmda_name": source.hmda_name if source else "",
                    "source_csv_name": source.csv_name if source else "",
                    "description": field.get("description", ""),
                    "semantic_type": field.get("semantic_type", ""),
                    "role": field.get("role", ""),
                    "query_value_type": field.get("query_value_type", ""),
                    "published_value_mode": field.get("published_value_mode", ""),
                    "published_labels": " | ".join(labels),
                    "published_values_json": (
                        json.dumps(published_values, ensure_ascii=False, separators=(",", ":"))
                        if published_values
                        else ""
                    ),
                    "source_field": source_name if source else "",
                    "companion_fields": " | ".join(companions[name]),
                    "query_guidance": field.get("query_guidance", ""),
                }
            )
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    args = parser.parse_args()
    path = export_application_schema(args.output, args.manifest)
    print(f"Wrote application schema CSV: {path}")


if __name__ == "__main__":
    main()
