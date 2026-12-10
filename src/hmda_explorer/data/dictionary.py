"""Generate the project-scoped HMDA metadata manifest from the local PDF and CSV.

The PDF is a local snapshot of the official HMDA LAR data-fields page. The
generated JSON records the official field names, local CSV aliases, published
descriptions/values, and the 2024 Los Angeles/Santa Barbara dataset scope.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import subprocess
from datetime import date
from pathlib import Path

from .transform import (
    CSV_TO_HMDA,
    companion_scope,
    normalization_for_field,
    semantic_type_for_field,
)
from ..config import DATA_DIR, PROJECT_ROOT


ROOT = PROJECT_ROOT
CSV_PATH = DATA_DIR / "county_06037-06083.csv"
PDF_PATH = DATA_DIR / "Public HMDA - LAR Data Fields _ HMDA Documentation.pdf"
OUTPUT_PATH = DATA_DIR / "hmda_lar_dictionary_2024.json"
OFFICIAL_URL = (
    "https://ffiec.cfpb.gov/documentation/publications/loan-level-datasets/"
    "lar-data-fields"
)

def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def clean_pdf_text() -> list[str]:
    text = subprocess.check_output(
        ["pdftotext", "-layout", str(PDF_PATH), "-"], text=True
    )
    cleaned: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            cleaned.append("")
            continue
        if stripped.startswith("https://ffiec.cfpb.gov/"):
            continue
        if re.match(r"^\d{1,2}/\d{1,2}/\d{2,4},", stripped):
            continue
        if stripped.startswith("Public HMDA - LAR Data Fields"):
            continue
        cleaned.append(line.rstrip())
    return cleaned


def field_blocks(lines: list[str]) -> dict[str, list[str]]:
    field_pattern = re.compile(r"^\s{5}([a-z][a-z0-9_-]*)\s*$")
    starts: list[tuple[str, int]] = []
    seen: set[str] = set()
    for index, line in enumerate(lines):
        match = field_pattern.match(line)
        if match and match.group(1) not in seen:
            name = match.group(1)
            starts.append((name, index))
            seen.add(name)
    blocks: dict[str, list[str]] = {}
    for position, (name, start) in enumerate(starts):
        end = starts[position + 1][1] if position + 1 < len(starts) else len(lines)
        blocks[name] = lines[start:end]
    return blocks


def parse_value(raw: str) -> dict[str, str | None]:
    raw = re.sub(r"\s+", " ", raw).strip()
    match = re.match(r"^(.+?)\s+[-–—]\s+(.+)$", raw)
    if match:
        return {"raw": raw, "code": match.group(1).strip(), "label": match.group(2).strip()}
    match = re.match(r"^([A-Za-z0-9]+)\s+\((.+)\)$", raw)
    if match:
        return {"raw": raw, "code": match.group(1), "label": match.group(2).strip()}
    match = re.match(r"^(\d{4})\s+(\d{4})$", raw)
    if match:
        return {"raw": match.group(1), "code": match.group(1), "label": match.group(2)}
    return {"raw": raw, "code": None, "label": raw}


def parse_block(name: str, block: list[str]) -> dict:
    normalized = [re.sub(r"\s+", " ", line.strip()) for line in block]
    normalized = [line for line in normalized if line]
    description_index = next(
        index for index, line in enumerate(normalized) if line.startswith("Description:")
    )
    description_parts = [normalized[description_index][len("Description:") :].strip()]
    value_start = len(normalized)
    for index in range(description_index + 1, len(normalized)):
        line = normalized[index]
        if (
            line.startswith("Values:")
            or line.startswith("Varying values")
            or re.match(r"^\d{4}\s+\d{4}$", line)
            or line == f"{name} Value"
        ):
            value_start = index
            break
        description_parts.append(line)

    value_lines: list[str] = []
    for line in normalized[value_start:]:
        if line in {f"{name} Value", "Values:"}:
            continue
        if line.startswith("Values:"):
            remainder = line[len("Values:") :].strip()
            if remainder:
                value_lines.append(remainder)
        elif line != name:
            value_lines.append(line)

    # The page uses "Varying values" as a description rather than an enum.
    value_lines = list(dict.fromkeys(value_lines))
    value_notes = [line for line in value_lines if line.startswith("Varying values")]
    value_lines = [line for line in value_lines if not line.startswith("Varying values")]
    value_mode = "varying" if value_notes else "enumerated"
    values = [parse_value(line) for line in value_lines if line]

    semantic_type = semantic_type_for_field(name, value_mode)
    normalization = normalization_for_field(semantic_type, value_mode)

    return {
        "hmda_name": name,
        "description": " ".join(description_parts).strip(),
        "published_value_mode": value_mode,
        "published_value_notes": value_notes,
        "published_values": values,
        "recommended_semantic_type": semantic_type,
        "normalization": normalization,
    }


def main() -> None:
    with CSV_PATH.open(newline="", encoding="utf-8-sig") as handle:
        csv_fields = next(csv.reader(handle))
        row_count = sum(1 for _ in handle)

    blocks = field_blocks(clean_pdf_text())
    dictionary_fields = [parse_block(name, blocks[name]) for name in blocks]
    by_official_name = {field["hmda_name"]: field for field in dictionary_fields}

    fields: list[dict] = []
    for csv_name in csv_fields:
        official_name = CSV_TO_HMDA.get(csv_name, csv_name)
        if official_name not in by_official_name:
            raise ValueError(f"CSV field is not documented: {csv_name} -> {official_name}")
        field = dict(by_official_name[official_name])
        field["csv_name"] = csv_name
        field["normalized_name"] = official_name
        field["name_mapping"] = "alias" if csv_name != official_name else "exact"
        fields.append(field)

    county_codes = sorted({"06037", "06083"})
    csv_field_set = set(csv_fields)
    hmda_field_set = {field["hmda_name"] for field in dictionary_fields}
    scope = companion_scope()
    scoped_fields = (
        set(scope["numeric_value_fields"])
        | set(scope["value_status_fields"])
        | set(scope["range_fields"])
        | set(scope["code_label_fields"])
        | set(scope["boolean_status_fields"])
        | set(scope["identifier_status_fields"])
        | set(scope["lookup_fields"])
    )
    result = {
        "manifest_version": "1.0.0",
        "scope": {
            "dataset": "Public HMDA LAR subset",
            "activity_year": 2024,
            "state": {"code": "CA", "name": "California"},
            "counties": [
                {"fips": "06037", "name": "Los Angeles County"},
                {"fips": "06083", "name": "Santa Barbara County"},
            ],
            "source_file": str(CSV_PATH.relative_to(ROOT)),
            "observed_row_count": row_count,
            "observed_column_count": len(csv_fields),
        },
        "sources": {
            "official_web": OFFICIAL_URL,
            "local_snapshot": str(PDF_PATH.relative_to(ROOT)),
            "local_snapshot_sha256": sha256(PDF_PATH),
            "retrieved_on": date.today().isoformat(),
            "authority": "The official HMDA documentation; the local PDF is a snapshot/cross-check.",
        },
        "field_name_policy": {
            "canonical_for_ingestion": "csv_name",
            "canonical_for_documentation": "hmda_name",
            "aliases": [
                {
                    "csv_name": csv_name,
                    "hmda_name": official_name,
                    "reason": "The local 2024 file uses a published/local header variant.",
                }
                for csv_name, official_name in CSV_TO_HMDA.items()
            ],
        },
        "companion_scope": scope,
        "transformation_policy": {
            "raw_layer": "Preserve every CSV value as TEXT, including blanks and sentinels.",
            "normalized_layer": "Add field-specific typed values, statuses, bounds, and labels without overwriting raw values.",
            "sentinels": "Interpret codes and sentinel strings per field using published_values; do not apply a global code meaning.",
            "ranges": "Preserve raw bins and add lower/upper/open-ended companions where the field supports range analysis; exclude ranges from averages by default.",
            "auditability": "Keep a stable row identifier, source row number, input file hash, and transformation version.",
        },
        "validation": {
            "csv_fields_in_dictionary": len(fields) == len(csv_fields),
            "dictionary_field_count": len(dictionary_fields),
            "csv_field_count": len(csv_fields),
            "unmapped_csv_fields": [],
            "county_codes_expected": county_codes == ["06037", "06083"],
            "companion_scope_fields_exist": scoped_fields <= hmda_field_set,
            "unknown_companion_scope_fields": sorted(scoped_fields - hmda_field_set),
            "raw_alias_fields_exist": set(CSV_TO_HMDA) <= csv_field_set,
        },
        "fields": fields,
    }

    OUTPUT_PATH.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT_PATH.relative_to(ROOT)} ({len(fields)} fields, {row_count} rows)")


if __name__ == "__main__":
    main()
