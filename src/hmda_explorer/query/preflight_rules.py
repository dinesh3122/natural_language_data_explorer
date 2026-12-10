"""Versioned deterministic rules used by the HMDA question preflight layer."""

from __future__ import annotations

import re


MONTH_PATTERN = re.compile(
    r"\b(?:january|february|march|april|may|june|july|august|september|"
    r"october|november|december|monthly|month|quarter|quarterly|date|dated)\b",
    re.IGNORECASE,
)
YEAR_PATTERN = re.compile(r"\b(?:19|20)\d{2}\b")

STATUS_PATTERN = re.compile(
    r"\b(?:exempt|exemptions|missing|not\s+applicable|not\s+provided|"
    r"not\s+available)\b",
    re.IGNORECASE,
)

AVERAGE_PATTERN = re.compile(r"\b(?:average|mean|avg)\b", re.IGNORECASE)

FIELD_ALIASES: dict[str, tuple[str, ...]] = {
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

STATUS_FIELD_LABELS: dict[str, str] = {
    "debt_to_income_ratio": "debt-to-income ratio",
    "combined_loan_to_value_ratio": "combined loan-to-value ratio",
    "rate_spread": "rate spread",
    "interest_rate": "interest rate",
    "income": "income",
    "loan_amount": "loan amount",
    "property_value": "property value",
}

OUT_OF_SCOPE_COUNTY_ALIASES: tuple[str, ...] = (
    "orange county",
    "san diego county",
    "ventura county",
    "riverside county",
    "san bernardino county",
)
