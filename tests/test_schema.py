import json
import sqlite3
from pathlib import Path

import pytest

from hmda_explorer.schema import SchemaCatalog, SchemaError, load_schema


ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "data" / "hmda_lar_dictionary_2024.json"


@pytest.fixture
def catalog() -> SchemaCatalog:
    return load_schema(MANIFEST_PATH)


def test_catalog_resolves_csv_and_official_aliases(catalog: SchemaCatalog):
    by_csv = catalog.field("loan_to_value_ratio")
    by_official = catalog.field("combined_loan_to_value_ratio")
    assert by_csv == by_official
    assert by_csv.normalized_name == "combined_loan_to_value_ratio"
    assert catalog.field("applicant_age").normalized_name == "ageapplicant"


def test_catalog_exposes_only_curated_application_columns(catalog: SchemaCatalog):
    columns = set(catalog.queryable_columns)
    assert "combined_loan_to_value_ratio_numeric" in columns
    assert "county_name" in columns
    assert "loan_to_value_ratio" not in columns
    assert "applicant_age" not in columns
    assert "_source_file_sha256" not in columns


def test_catalog_prompt_schema_contains_dictionary_semantics(catalog: SchemaCatalog):
    field = next(item for item in catalog.prompt_schema() if item["name"] == "action_taken")
    assert field["description"]
    assert {item["code"] for item in field["published_values"] if item["code"]} >= {"1", "3"}


def test_validate_database_schema_accepts_expected_view(catalog: SchemaCatalog):
    connection = sqlite3.connect(":memory:")
    columns = catalog.queryable_columns
    definitions = ", ".join(f'"{column}" TEXT' for column in columns)
    select_list = ", ".join('"' + column + '"' for column in columns)
    connection.execute(f'CREATE TABLE source_fixture ({definitions})')
    connection.execute(f"CREATE VIEW v_hmda_applications AS SELECT {select_list} FROM source_fixture")

    catalog.validate_database_schema(connection)


def test_validate_database_schema_rejects_missing_column(catalog: SchemaCatalog):
    connection = sqlite3.connect(":memory:")
    columns = list(catalog.queryable_columns)
    columns.remove("county_name")
    definitions = ", ".join(f'"{column}" TEXT' for column in columns)
    select_list = ", ".join('"' + column + '"' for column in columns)
    connection.execute(f'CREATE TABLE source_fixture ({definitions})')
    connection.execute(f"CREATE VIEW v_hmda_applications AS SELECT {select_list} FROM source_fixture")

    with pytest.raises(SchemaError, match="missing"):
        catalog.validate_database_schema(connection)
