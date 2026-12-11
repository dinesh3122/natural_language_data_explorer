"""Build the semantic metadata sent to query-generation and retrieval."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Mapping, Sequence

if TYPE_CHECKING:
    from .schema import CompanionColumn, FieldMetadata


COLUMN_UNITS = {
    "ageapplicant": "years",
    "co-applicant_age": "years",
    "combined_loan_to_value_ratio": "percent",
    "debt_to_income_ratio": "percent",
    "discount_points": "dollars",
    "ffiec_msa_md_median_family_income": "dollars",
    "income": "thousands of dollars",
    "interest_rate": "percent",
    "intro_rate_period": "months",
    "lender_credits": "dollars",
    "loan_amount": "dollars",
    "loan_term": "months",
    "multifamily_affordable_units": "percent of total units",
    "origination_charges": "dollars",
    "prepayment_penalty_term": "months",
    "property_value": "dollars",
    "rate_spread": "percentage points",
    "total_loan_costs": "dollars",
    "total_points_and_fees": "dollars",
    "tract_median_age_of_housing_units": "years",
    "tract_minority_population_percent": "percent",
    "tract_to_msa_income_percentage": "percent",
}


def build_prompt_schema(
    *,
    fields: Sequence[FieldMetadata],
    companion_scope: Mapping[str, Any],
    dataset_scope: Mapping[str, Any],
    companion_columns: Sequence[CompanionColumn],
    queryable_columns: Sequence[str],
) -> list[dict[str, Any]]:
    """Create prompt fields from validated dictionary and companion metadata."""
    subjects = {
        field.normalized_name: field.normalized_name.replace("_", " ")
        for field in fields
    }
    if "ageapplicant" in subjects:
        subjects["ageapplicant"] = "applicant age"

    fields_by_name = {field.normalized_name: field for field in fields}
    metadata: dict[str, dict[str, Any]] = {
        field.normalized_name: {
            "name": field.normalized_name,
            "description": field.description,
            "semantic_type": field.semantic_type,
            "published_value_mode": field.published_value_mode,
            "published_values": list(field.published_values),
            "role": "source_semantic_field",
            "query_value_type": (
                "label" if field.semantic_type == "coded_categorical" else "source_value"
            ),
        }
        for field in fields
    }
    for field in fields:
        if field.semantic_type == "coded_categorical":
            metadata[field.normalized_name]["query_guidance"] = (
                "Values are human-readable HMDA labels; compare with a named parameter."
            )
        if field.normalized_name == "derived_ethnicity":
            metadata[field.normalized_name]["description"] = (
                "Single aggregated ethnicity categorization. Overall applicant or "
                "borrower ethnicity for each mortgage application, including whether "
                "applicants were recorded as Hispanic or Latino."
            )
        elif field.normalized_name in {"derived_race", "derived_sex"}:
            category = field.normalized_name.removeprefix("derived_")
            metadata[field.normalized_name]["description"] = (
                f"{field.description.rstrip('.')}. "
                f"Use for overall applicant or borrower {category} across applications."
            )

    for column in companion_columns:
        field_name = column.source_field
        if column.role == "derived_lookup":
            metadata[column.name] = {
                "name": column.name,
                "description": "County name from the county FIPS lookup. Use for geographic filters and grouping.",
                "semantic_type": "categorical",
                "role": "derived_lookup",
                "query_value_type": "label",
                "query_guidance": "Use the county name rather than the FIPS code for user-facing filters.",
                "published_values": [
                    {"raw": county["name"], "code": county["fips"], "label": county["name"]}
                    for county in dataset_scope.get("counties", ())
                ],
            }
            continue

        if field_name is None:
            raise ValueError(f"Companion column has no source field: {column.name}")
        subject = subjects[field_name]
        source = fields_by_name[field_name]

        if column.role == "numeric_companion":
            units = COLUMN_UNITS.get(field_name)
            measure_subject = "applicant income" if field_name == "income" else subject
            measure = f"{measure_subject} in {units}" if units else measure_subject
            use = (
                f"Use for the average, median, or numeric comparisons of {measure_subject}."
            )
            if field_name in companion_scope["range_fields"]:
                use += " Published bins use the separate range bounds."
            metadata[column.name] = {
                "name": column.name,
                "description": f"Reported numeric {measure}. {use}",
                "semantic_type": "numeric_companion",
                "role": "numeric_companion",
            }
        elif column.role == "status_companion":
            for status_source in column.status_sources:
                if status_source == "value_status_fields":
                    description = (
                        f"Find loans or applications with missing, exempt, or unavailable {subject}. "
                        "This reporting status records missing for a blank, exempt for an exemption, "
                        "and dictionary_value for special codes such as NA."
                    )
                    if source.semantic_type == "age_bin_or_sentinel":
                        description = (
                            f"Reporting status for {subject}. Use to count missing (blank) and "
                            "dictionary_value (published age sentinel) records."
                        )
                        guidance = "range indicates a published age band."
                    elif field_name in companion_scope["range_fields"]:
                        guidance = "numeric indicates a parsed number. range indicates a parsed bin."
                    else:
                        guidance = "numeric indicates a parsed number."
                    metadata[column.name] = {
                        "name": column.name,
                        "description": description,
                        "semantic_type": "status_companion",
                        "role": "status_companion",
                        "query_guidance": guidance,
                    }
                elif status_source == "identifier_status_fields":
                    metadata[column.name] = {
                        "name": column.name,
                        "description": (
                            f"Identifier reporting status for {subject}. "
                            "missing means blank, dictionary_value means a published special value, "
                            "and valid means a supplied identifier."
                        ),
                        "semantic_type": "status_companion",
                        "role": "status_companion",
                    }
                elif status_source == "boolean_status_fields":
                    metadata[column.name] = {
                        "name": column.name,
                        "description": (
                            f"Reporting status for {subject}. "
                            "Use to count missing (blank) or dictionary_value (such as NA) responses. "
                            "Reported answers have status yes or no."
                        ),
                        "semantic_type": "status_companion",
                        "role": "status_companion",
                    }
                else:
                    raise ValueError(
                        f"Unsupported status source {status_source!r} for {column.name}"
                    )
        elif column.role == "range_companion":
            units = COLUMN_UNITS.get(field_name)
            published_range = f"published {subject} range"
            if units:
                published_range += f", in {units}"
            descriptions = {
                "lower": (
                    f"Lower endpoint of the {published_range}. "
                    "Use for the minimum boundary or start of the reported band."
                ),
                "upper": (
                    f"Upper endpoint of the {published_range}. "
                    "Use for the maximum boundary or end of the reported band."
                ),
                "is_open_ended": (
                    f"Open-ended {subject} bin flag. "
                    "1 means the bin has no bound on one side. 0 means a bounded bin or exact value."
                ),
            }
            if column.part is None:
                raise ValueError(f"Range companion has no part: {column.name}")
            metadata[column.name] = {
                "name": column.name,
                "description": descriptions[column.part],
                "semantic_type": "range_companion",
                "role": "range_companion",
            }
        elif column.role == "label_companion":
            metadata[column.name] = {
                "name": column.name,
                "description": (
                    f"Decoded categorical label for {subject}. "
                    "Use the published text values for filtering and grouping."
                ),
                "semantic_type": "label_companion",
                "role": "label_companion",
                "published_value_mode": source.published_value_mode,
                "published_values": list(source.published_values),
                "query_value_type": "label",
                "query_guidance": (
                    f"Use this human-readable label companion instead of the raw coded field {field_name}."
                ),
            }
        elif column.role == "boolean_companion":
            metadata[column.name] = {
                "name": column.name,
                "description": (
                    f"Yes/no flag. {source.description.rstrip('.')}. "
                    "Use 1 for a reported yes and 0 for a reported no."
                ),
                "semantic_type": "boolean_companion",
                "role": "boolean_companion",
            }
        else:
            raise ValueError(f"Unsupported companion role: {column.role!r}")

    metadata["row_id"] = {
        "name": "row_id",
        "description": "Stable identifier for an individual application row.",
        "semantic_type": "identifier",
        "role": "identifier",
    }
    return [metadata[name] for name in queryable_columns]
