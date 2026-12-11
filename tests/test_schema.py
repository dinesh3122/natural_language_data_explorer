import copy
import json
import sqlite3
from pathlib import Path

import pytest

from hmda_explorer.schema import (
    APPLICATION_VIEW,
    INTERNAL_NORMALIZED_COLUMNS,
    NORMALIZED_TABLE,
    RAW_TABLE,
    SchemaCatalog,
    SchemaError,
    companion_columns,
    expected_normalized_columns,
    load_schema,
)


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
    assert "action_taken_label" in columns
    assert "action_taken" not in columns
    assert "interest_rate" not in columns
    assert "loan_amount" not in columns
    assert "interest_rate_numeric" in columns
    assert "interest_rate_status" in columns
    assert "applicant_ethnicity-1" not in columns
    assert "loan_to_value_ratio" not in columns
    assert "applicant_age" not in columns
    assert "_source_file_sha256" not in columns
    for field in ("lien_status", "hoepa_status"):
        assert field not in columns
        assert f"{field}_label" in columns


def test_companion_descriptors_drive_storage_and_prompt_columns(catalog: SchemaCatalog):
    descriptors = companion_columns(catalog.scope)
    normalized_types = dict(expected_normalized_columns(catalog.manifest))
    prompt_fields = {field["name"]: field for field in catalog.prompt_schema()}

    for descriptor in descriptors:
        assert normalized_types[descriptor.name] == descriptor.sql_type
        assert prompt_fields[descriptor.name]["role"] == descriptor.role

    age_status = next(
        item for item in descriptors if item.name == "ageapplicant_status"
    )
    assert age_status.status_sources == ("value_status_fields",)
    assert "county_name" in prompt_fields


def test_database_object_names_are_shared_by_consumers():
    from hmda_explorer.data import bootstrap, validation
    from hmda_explorer.query import guardrails

    assert bootstrap.INTERNAL_NORMALIZED_COLUMNS is INTERNAL_NORMALIZED_COLUMNS
    assert bootstrap.RAW_TABLE == validation.RAW_TABLE == RAW_TABLE
    assert bootstrap.NORMALIZED_TABLE == validation.NORMALIZED_TABLE == NORMALIZED_TABLE
    assert bootstrap.APPLICATION_VIEW == guardrails.APPLICATION_VIEW == APPLICATION_VIEW


def test_catalog_prompt_schema_contains_dictionary_semantics(catalog: SchemaCatalog):
    field = next(
        item for item in catalog.prompt_schema() if item["name"] == "action_taken_label"
    )
    assert field["description"]
    assert {item["code"] for item in field["published_values"] if item["code"]} >= {"1", "3"}
    assert field["query_value_type"] == "label"
    assert "raw coded field action_taken" in field["query_guidance"]


def test_catalog_rejects_a_dictionary_field_without_description(catalog: SchemaCatalog):
    manifest = copy.deepcopy(catalog.manifest)
    manifest["fields"][0]["description"] = ""

    with pytest.raises(SchemaError, match="missing a description"):
        SchemaCatalog(manifest)


def test_catalog_rejects_an_unlabeled_categorical_dictionary_value(catalog: SchemaCatalog):
    manifest = copy.deepcopy(catalog.manifest)
    field = next(
        item
        for item in manifest["fields"]
        if item["recommended_semantic_type"] == "coded_categorical"
    )
    field["published_values"][0]["label"] = ""

    with pytest.raises(SchemaError, match="unlabeled value"):
        SchemaCatalog(manifest)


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
