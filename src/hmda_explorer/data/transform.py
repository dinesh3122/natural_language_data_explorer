"""Field-level transformation rules for the 2024 HMDA SQLite layer.

This module owns the project-specific companion scope and value parsing. It is
kept separate from ``generate_hmda_dictionary.py``, which only extracts and
validates official metadata. The raw CSV is never modified by these helpers.
"""

from __future__ import annotations

import re
from typing import Any


IDENTIFIER_FIELDS = {
    "lei",
    "derived_msa-md",
    "state_code",
    "county_code",
    "census_tract",
}

# The raw CSV uses two local header variants. All derived/normalized columns
# use the official HMDA names below.
CSV_TO_HMDA = {
    "loan_to_value_ratio": "combined_loan_to_value_ratio",
    "applicant_age": "ageapplicant",
}

COUNTY_NAME_BY_CODE = {
    "06037": "Los Angeles County",
    "06083": "Santa Barbara County",
}

NUMERIC_FIELDS = {
    "activity_year",
    "loan_amount",
    "interest_rate",
    "rate_spread",
    "total_loan_costs",
    "total_points_and_fees",
    "origination_charges",
    "discount_points",
    "lender_credits",
    "loan_term",
    "prepayment_penalty_term",
    "intro_rate_period",
    "property_value",
    "multifamily_affordable_units",
    "income",
    "tract_population",
    "tract_minority_population_percent",
    "ffiec_msa_md_median_family_income",
    "tract_to_msa_income_percentage",
    "tract_owner_occupied_units",
    "tract_one_to_four_family_homes",
    "tract_median_age_of_housing_units",
}

RANGE_FIELDS = {
    "combined_loan_to_value_ratio",
    "interest_rate",
    "rate_spread",
    "debt_to_income_ratio",
    "ageapplicant",
    "co-applicant_age",
    "total_units",
}

NUMERIC_COMPANION_FIELDS = [
    "loan_amount",
    "combined_loan_to_value_ratio",
    "interest_rate",
    "rate_spread",
    "total_loan_costs",
    "total_points_and_fees",
    "origination_charges",
    "discount_points",
    "lender_credits",
    "loan_term",
    "prepayment_penalty_term",
    "intro_rate_period",
    "property_value",
    "multifamily_affordable_units",
    "income",
    "debt_to_income_ratio",
    "tract_population",
    "tract_minority_population_percent",
    "ffiec_msa_md_median_family_income",
    "tract_to_msa_income_percentage",
    "tract_owner_occupied_units",
    "tract_one_to_four_family_homes",
    "tract_median_age_of_housing_units",
]

VALUE_STATUS_COMPANION_FIELDS = [
    "combined_loan_to_value_ratio",
    "interest_rate",
    "rate_spread",
    "total_loan_costs",
    "total_points_and_fees",
    "origination_charges",
    "discount_points",
    "lender_credits",
    "loan_term",
    "prepayment_penalty_term",
    "intro_rate_period",
    "property_value",
    "multifamily_affordable_units",
    "income",
    "debt_to_income_ratio",
    "total_units",
    "ageapplicant",
    "co-applicant_age",
]

RANGE_COMPANION_FIELDS = [
    "debt_to_income_ratio",
    "total_units",
    "ageapplicant",
    "co-applicant_age",
]

CODE_LABEL_COMPANION_FIELDS = [
    "conforming_loan_limit",
    "action_taken",
    "purchaser_type",
    "preapproval",
    "loan_type",
    "loan_purpose",
    "lien_status",
    "reverse_mortgage",
    "open-end_line_of_credit",
    "business_or_commercial_purpose",
    "hoepa_status",
    "negative_amortization",
    "interest_only_payment",
    "balloon_payment",
    "other_nonamortizing_features",
    "construction_method",
    "occupancy_type",
    "manufactured_home_secured_property_type",
    "manufactured_home_land_property_interest",
    "applicant_credit_score_type",
    "co-applicant_credit_score_type",
    "applicant_ethnicity_observed",
    "co-applicant_ethnicity_observed",
    "applicant_race_observed",
    "co-applicant_race_observed",
    "applicant_sex",
    "co-applicant_sex",
    "applicant_sex_observed",
    "co-applicant_sex_observed",
    "submission_of_application",
    "initially_payable_to_institution",
    *(f"applicant_ethnicity-{i}" for i in range(1, 6)),
    *(f"co-applicant_ethnicity-{i}" for i in range(1, 6)),
    *(f"applicant_race-{i}" for i in range(1, 6)),
    *(f"co-applicant_race-{i}" for i in range(1, 6)),
    *(f"aus-{i}" for i in range(1, 6)),
    *(f"denial_reason-{i}" for i in range(1, 5)),
]

BOOLEAN_STATUS_COMPANION_FIELDS = [
    "applicant_age_above_62",
    "co-applicant_age_above_62",
]

IDENTIFIER_STATUS_COMPANION_FIELDS = ["state_code", "census_tract"]

LOOKUP_COMPANION_FIELDS = {
    "county_code": {
        "companion": "county_name",
        "description": "Dataset-scoped FIPS label for Los Angeles or Santa Barbara.",
        "values": COUNTY_NAME_BY_CODE,
    }
}


def semantic_type_for_field(name: str, value_mode: str) -> str:
    """Return the conservative project semantic type for a documented field."""
    if name == "activity_year":
        return "integer"
    if name in IDENTIFIER_FIELDS:
        return "identifier"
    if name in {"ageapplicant", "co-applicant_age"}:
        return "age_bin_or_sentinel"
    if name in RANGE_FIELDS:
        return "range_or_sentinel"
    if name in NUMERIC_FIELDS:
        return "numeric_or_sentinel"
    if value_mode == "enumerated":
        return "coded_categorical"
    return "text_or_code"


def normalization_for_field(semantic_type: str, value_mode: str) -> dict[str, Any]:
    normalization: dict[str, Any] = {
        "preserve_source_value": True,
        "raw_storage_type": "TEXT",
        "decode_published_values": value_mode == "enumerated",
        "status_semantics": "field_specific_from_hmda_dictionary",
    }
    if semantic_type in {"numeric_or_sentinel", "range_or_sentinel", "age_bin_or_sentinel"}:
        normalization.update(
            {
                "recommended_numeric_value": True,
                "recommended_value_status": True,
            }
        )
    if semantic_type in {"range_or_sentinel", "age_bin_or_sentinel"}:
        normalization.update(
            {
                "recommended_lower_bound": True,
                "recommended_upper_bound": True,
                "recommended_open_ended_flag": True,
            }
        )
    return normalization


def companion_scope() -> dict[str, Any]:
    """Return the approved companion-column scope for the normalized layer."""
    return {
        "principle": "Keep raw values in hmda_raw; add only the derived companions needed for typed SQL, field-specific status/range semantics, or human-readable code labels.",
        "numeric_value_fields": NUMERIC_COMPANION_FIELDS,
        "value_status_fields": VALUE_STATUS_COMPANION_FIELDS,
        "range_fields": {
            field: {
                "companions": [
                    f"{field}_lower",
                    f"{field}_upper",
                    f"{field}_is_open_ended",
                ],
                "note": "Preserve the published bin; do not use a midpoint for averages by default.",
            }
            for field in RANGE_COMPANION_FIELDS
        },
        "code_label_fields": CODE_LABEL_COMPANION_FIELDS,
        "boolean_status_fields": BOOLEAN_STATUS_COMPANION_FIELDS,
        "identifier_status_fields": IDENTIFIER_STATUS_COMPANION_FIELDS,
        "lookup_fields": LOOKUP_COMPANION_FIELDS,
        "no_derived_companion_needed_now": [
            "activity_year",
            "lei",
            "derived_msa-md",
            "derived_loan_product_type",
            "derived_dwelling_category",
            "derived_ethnicity",
            "derived_race",
            "derived_sex",
        ],
    }


def parse_numeric(raw: str) -> float | None:
    """Parse numeric strings, including scientific notation, without coercion."""
    if raw == "":
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def county_name_for_code(county_code: str) -> str | None:
    """Return the dataset-scoped county label without guessing other geography."""
    return COUNTY_NAME_BY_CODE.get(county_code)


def parse_range(raw: str) -> tuple[float | None, float | None, bool] | None:
    """Parse exact, bounded, and open-ended numeric bins."""
    value = raw.strip().replace("%", "")
    numeric = parse_numeric(value)
    if numeric is not None:
        return numeric, numeric, False
    if value.startswith(">"):
        return parse_numeric(value[1:].strip()), None, True
    if value.startswith("<"):
        return None, parse_numeric(value[1:].strip()), True
    match = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*-\s*(?:<\s*)?([+-]?(?:\d+(?:\.\d*)?|\.\d+))", value)
    if match:
        return float(match.group(1)), float(match.group(2)), False
    return None


def _published_lookup(field_metadata: dict[str, Any]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for item in field_metadata.get("published_values", []):
        raw = item.get("raw")
        code = item.get("code")
        label = item.get("label")
        if raw and label:
            lookup[raw] = label
        if code and label:
            lookup[code] = label
    return lookup


def transform_value(
    raw: str,
    field_metadata: dict[str, Any],
    *,
    is_range_field: bool = False,
) -> dict[str, Any]:
    """Convert one raw value while retaining its original representation.

    ``dictionary_value`` deliberately remains a generic status. Values such as
    ``NA`` and ``8888`` are not assigned a universal meaning; callers should
    consult the field's published dictionary values.
    """
    result: dict[str, Any] = {"raw": raw, "numeric": None, "status": None}
    if raw == "":
        result["status"] = "missing"
        return result

    if is_range_field and any(token in raw for token in ("<", ">", "-", "%")):
        parsed = parse_range(raw)
        if parsed is not None:
            lower, upper, open_ended = parsed
            result.update(
                {
                    "lower": lower,
                    "upper": upper,
                    "is_open_ended": open_ended,
                    "status": "range",
                }
            )
            return result

    published_label = _published_lookup(field_metadata).get(raw)
    semantic_type = field_metadata.get("recommended_semantic_type")
    if published_label is not None and semantic_type in {
        "coded_categorical",
        "age_bin_or_sentinel",
    }:
        result["status"] = "dictionary_value"
        result["label"] = published_label
        return result

    numeric = parse_numeric(raw)
    if numeric is not None:
        result["numeric"] = numeric
        result["status"] = "numeric"
        if is_range_field:
            result.update({"lower": numeric, "upper": numeric, "is_open_ended": False})
        return result

    result["status"] = "exempt" if raw == "Exempt" else "dictionary_value"
    if published_label is not None:
        result["label"] = published_label
    return result
