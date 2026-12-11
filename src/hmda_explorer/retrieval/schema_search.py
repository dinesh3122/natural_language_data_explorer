"""Build searchable documents from the application schema."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .errors import SchemaRetrievalError


BASE_FIELD_SEARCH_ALIASES = {
    "debt_to_income_ratio": (
        "debt-to-income ratio",
        "debt to income ratio",
        "debt-to-income",
        "debt to income",
        "dti",
    ),
    "combined_loan_to_value_ratio": (
        "combined loan-to-value ratio",
        "combined loan to value ratio",
        "combined loan-to-value",
        "combined loan to value",
        "combined ltv",
        "cltv",
    ),
    "rate_spread": ("rate spread",),
    "interest_rate": ("interest rate",),
    "ageapplicant": ("applicant age", "borrower age"),
    "co-applicant_age": ("co-applicant age", "coapplicant age"),
    "total_units": ("total units", "number of units"),
}

COLUMN_SEARCH_ALIASES = {
    "action_taken_label": ("application outcome", "application decision"),
    "applicant_age_above_62_boolean": ("applicant age 62 or older",),
    "co-applicant_age_above_62_boolean": ("co-applicant age 62 or older",),
    "derived_ethnicity": ("overall applicant ethnicity", "combined borrower ethnicity"),
    "derived_race": ("overall applicant race", "combined borrower race"),
    "derived_sex": ("overall applicant sex", "combined borrower sex"),
    "loan_amount_numeric": ("loan value", "mortgage amount", "principal"),
}


def _dedupe(values: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value.strip() for value in values if value.strip()))


def _base_field_name(name: str) -> str:
    for suffix in (
        "_numeric",
        "_status",
        "_lower",
        "_upper",
        "_is_open_ended",
        "_label",
        "_boolean",
    ):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def build_field_search_text(
    field: Mapping[str, Any],
    *,
    source_definition: str = "",
    observed_labels: Sequence[str] = (),
) -> str:
    """Build the BM25/embedding document for one queryable column."""
    name = str(field["name"])
    base_name = _base_field_name(name)
    aliases = (
        *BASE_FIELD_SEARCH_ALIASES.get(base_name, ()),
        *COLUMN_SEARCH_ALIASES.get(name, ()),
    )

    labels = list(observed_labels[:3])
    if field.get("query_value_type") == "label" or field.get("semantic_type") in {
        "categorical",
        "coded_categorical",
    }:
        labels.extend(
            str(value["label"])
            for value in field.get("published_values", ())
            if isinstance(value, Mapping) and isinstance(value.get("label"), str)
        )
    parts = [
        str(field.get("description", "")),
        f"Column {name}.",
    ]
    if aliases:
        parts.append(f"Also called {', '.join(_dedupe(aliases))}.")
    if source_definition:
        parts.append(f"{source_definition.rstrip('.')}.")
    if values := _dedupe(labels):
        parts.append(f"Category values include {', '.join(values)}.")
    return " ".join(_dedupe(parts))


def build_field_search_texts(
    catalog: Any,
    *,
    observed_labels: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, str]:
    """Build validated search text for every application-facing field."""
    observed_labels = dict(observed_labels or {})
    if not observed_labels.get("county_name"):
        observed_labels["county_name"] = tuple(
            str(county["name"])
            for county in catalog.manifest["scope"].get("counties", ())
            if county.get("name")
        )
    texts: dict[str, str] = {}
    for field in catalog.prompt_schema():
        name = str(field["name"])
        role = field.get("role")
        base_name = _base_field_name(name)
        field_observed_labels = observed_labels.get(name, ())
        if role == "label_companion":
            field_observed_labels = observed_labels.get(
                base_name, field_observed_labels
            )
        source_definition = (
            catalog.field(base_name).description
            if role in {"label_companion", "numeric_companion"}
            else ""
        )
        if not str(field.get("description", "")).strip():
            raise SchemaRetrievalError(f"Field is missing a description: {name}")
        if (
            field.get("semantic_type") in {"coded_categorical", "categorical"}
            and not field.get("published_values")
            and not observed_labels.get(name)
        ):
            raise SchemaRetrievalError(f"Categorical field is missing labels: {name}")
        texts[name] = build_field_search_text(
            field,
            source_definition=source_definition,
            observed_labels=field_observed_labels,
        )
    return texts
