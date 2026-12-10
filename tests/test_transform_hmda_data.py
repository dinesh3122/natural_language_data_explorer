import json
from pathlib import Path

import pytest

from hmda_explorer.data.transform import (
    companion_scope,
    county_name_for_code,
    parse_numeric,
    parse_range,
    transform_value,
)


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "data" / "hmda_lar_dictionary_2024.json").read_text())


def field(name: str) -> dict:
    return next(item for item in MANIFEST["fields"] if item["csv_name"] == name)


def test_numeric_parser_preserves_non_numeric_values():
    assert parse_numeric("1.0805E7") == pytest.approx(10805000.0)
    assert parse_numeric("80.00000") == pytest.approx(80.0)
    assert parse_numeric("") is None
    assert parse_numeric("NA") is None


def test_range_parser_handles_exact_bounded_and_open_ended_values():
    assert parse_range("36%") == (36.0, 36.0, False)
    assert parse_range("50%-60%") == (50.0, 60.0, False)
    assert parse_range("20%-<30%") == (20.0, 30.0, False)
    assert parse_range(">60%") == (60.0, None, True)
    assert parse_range("<25") == (None, 25.0, True)


def test_transform_value_distinguishes_numeric_missing_exempt_and_dictionary_values():
    ltv = field("loan_to_value_ratio")
    assert transform_value("80", ltv) == {
        "raw": "80",
        "numeric": 80.0,
        "status": "numeric",
    }
    assert transform_value("", ltv)["status"] == "missing"
    assert transform_value("Exempt", ltv)["status"] == "exempt"
    assert transform_value("NA", ltv)["status"] == "dictionary_value"


def test_transform_value_parses_ranges_without_inventing_midpoints():
    dti = field("debt_to_income_ratio")
    result = transform_value("50%-60%", dti, is_range_field=True)
    assert result == {
        "raw": "50%-60%",
        "numeric": None,
        "status": "range",
        "lower": 50.0,
        "upper": 60.0,
        "is_open_ended": False,
    }


def test_transform_value_decodes_published_codes_without_treating_them_as_measures():
    action = field("action_taken")
    result = transform_value("3", action)
    assert result["status"] == "dictionary_value"
    assert result["numeric"] is None
    assert result["label"] == "Application denied"


def test_county_mapping_is_scoped_to_the_dataset():
    assert county_name_for_code("06037") == "Los Angeles County"
    assert county_name_for_code("06083") == "Santa Barbara County"
    assert county_name_for_code("06001") is None


def test_companion_scope_uses_official_normalized_names():
    scope = companion_scope()
    assert "combined_loan_to_value_ratio" in scope["numeric_value_fields"]
    assert "loan_to_value_ratio" not in scope["numeric_value_fields"]
    assert "ageapplicant" in scope["range_fields"]
    assert scope["lookup_fields"]["county_code"]["companion"] == "county_name"
