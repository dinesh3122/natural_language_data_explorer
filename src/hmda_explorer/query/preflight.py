"""Deterministic dataset-capability and ambiguity checks before model calls."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

MONTH_PATTERN = re.compile(
    r"\b(?:january|february|march|april|june|july|august|september|"
    r"october|november|december|monthly|month|quarter|quarterly|date|dated)\b"
    r"|\b(?:in|during|for|from|through|until|since|before|after|of|by|about|between)\s+may\b"
    r"|\bmay\s+(?:\d{1,4}\b|applications?\b|originations?\b|denials?\b)"
    r"|^may[?!.]?$",
    re.IGNORECASE,
)
# A four-digit amount or identifier can have the same digits as an activity year.
QUANTITY_PATTERN = re.compile(
    r"(?:\$\s*|\busd\s+)\d[\d,.]*"
    r"|\b\d[\d,.]*\s*(?:usd|dollars?|months?|percent|basis points)\b",
    re.IGNORECASE,
)
YEAR_PATTERN = re.compile(r"\b(?:19|20)\d{2}\b")
YEAR_PERIOD_PATTERN = re.compile(
    rf"(?:^|\b(?:in|for|during|since|before|after|from|through|until|between|compare|years?)\s+)"
    rf"{YEAR_PATTERN.pattern}(?:\s*(?:[-–—/,]|and|or|to|through|vs\.?|versus|with)\s*{YEAR_PATTERN.pattern})*"
    rf"|{YEAR_PATTERN.pattern}(?=\s+(?:hmda|data|calendar year|activity year)\b)",
    re.IGNORECASE,
)

OUT_OF_SCOPE_COUNTY_ALIASES: tuple[str, ...] = (
    "orange county",
    "san diego county",
    "ventura county",
    "riverside county",
    "san bernardino county",
)


PreflightDecision = Literal["proceed", "refusal"]


@dataclass(frozen=True)
class PreflightIssue:
    code: str
    message: str


@dataclass(frozen=True)
class PreflightResult:
    decision: PreflightDecision
    refusal_reason: str | None = None
    issues: tuple[PreflightIssue, ...] = ()

    @property
    def reason_codes(self) -> tuple[str, ...]:
        return tuple(issue.code for issue in self.issues)


class PreflightChecker:
    """Apply narrow, versioned rules without calling a model or executing SQL."""

    def __init__(self, catalog: Any, *, max_issues: int = 2):
        if max_issues <= 0:
            raise ValueError("max_issues must be positive")
        self.catalog = catalog
        self.max_issues = max_issues
        scope = catalog.manifest["scope"]
        self.activity_year = int(scope["activity_year"])
        self.counties = {
            str(county["fips"]): str(county["name"])
            for county in scope.get("counties", [])
        }

    def check(self, question: str) -> PreflightResult:
        normalized = self._normalize(question)
        issues: list[PreflightIssue] = []
        self._add_issue(issues, self._activity_year_issue(normalized))
        self._add_issue(issues, self._county_scope_issue(normalized))
        self._add_issue(issues, self._time_granularity_issue(normalized))
        issues = issues[: self.max_issues]
        if not issues:
            return PreflightResult(decision="proceed")
        return PreflightResult(
            decision="refusal",
            refusal_reason=" ".join(issue.message for issue in issues),
            issues=tuple(issues),
        )

    @staticmethod
    def _normalize(question: str) -> str:
        return re.sub(r"\s+", " ", question.casefold()).strip()

    def _add_issue(
        self,
        issues: list[PreflightIssue],
        issue: PreflightIssue | None,
    ) -> None:
        if issue is not None and len(issues) < self.max_issues:
            issues.append(issue)

    def _activity_year_issue(self, question: str) -> PreflightIssue | None:
        text = QUANTITY_PATTERN.sub(" ", question)
        years = {
            int(value)
            for period in YEAR_PERIOD_PATTERN.finditer(text)
            for value in YEAR_PATTERN.findall(period.group())
        }
        unsupported = sorted(year for year in years if year != self.activity_year)
        if not unsupported:
            return None
        return PreflightIssue(
            code="unsupported_activity_year",
            message=(
                f"The dataset contains activity year {self.activity_year}, "
                f"not {', '.join(str(year) for year in unsupported)}."
            ),
        )

    def _county_scope_issue(self, question: str) -> PreflightIssue | None:
        for county in OUT_OF_SCOPE_COUNTY_ALIASES:
            if county in question:
                available = tuple(self.counties.values())
                return PreflightIssue(
                    code="unsupported_county",
                    message=f"The dataset only covers {' and '.join(available)}.",
                )
        return None

    def _time_granularity_issue(self, question: str) -> PreflightIssue | None:
        if not MONTH_PATTERN.search(question):
            return None
        return PreflightIssue(
            code="unsupported_time_granularity",
            message=(
                f"The dataset contains annual {self.activity_year} records but does not include "
                "an application month or date."
            ),
        )
