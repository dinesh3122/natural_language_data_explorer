"""Versioned deterministic rules used by the HMDA question preflight layer."""

from __future__ import annotations

import re


MONTH_PATTERN = re.compile(
    r"\b(?:january|february|march|april|may|june|july|august|september|"
    r"october|november|december|monthly|month|quarter|quarterly|date|dated)\b",
    re.IGNORECASE,
)
YEAR_PATTERN = re.compile(r"\b(?:19|20)\d{2}\b")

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

OUT_OF_SCOPE_COUNTY_ALIASES: tuple[str, ...] = (
    "orange county",
    "san diego county",
    "ventura county",
    "riverside county",
    "san bernardino county",
)
