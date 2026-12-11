"""Deterministic dataset-capability and ambiguity checks before model calls."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from .preflight_rules import (
    MONTH_PATTERN,
    OUT_OF_SCOPE_COUNTY_ALIASES,
    YEAR_PATTERN,
)


PreflightDecision = Literal["proceed", "clarification", "refusal"]


@dataclass(frozen=True)
class PreflightIssue:
    code: str
    message: str
    candidates: tuple[str, ...] = ()


@dataclass(frozen=True)
class PreflightResult:
    decision: PreflightDecision
    clarification: str | None = None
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
            decision="clarification",
            clarification=self._clarification(issues),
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
        years = {int(value) for value in YEAR_PATTERN.findall(question)}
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
                    message="The dataset only covers Los Angeles and Santa Barbara counties.",
                    candidates=available,
                )
        return None

    def _time_granularity_issue(self, question: str) -> PreflightIssue | None:
        if not MONTH_PATTERN.search(question):
            return None
        return PreflightIssue(
            code="unsupported_time_granularity",
            message=(
                "The dataset contains annual 2024 records but does not include "
                "an application month or date."
            ),
        )

    def _clarification(self, issues: list[PreflightIssue]) -> str:
        parts: list[str] = []
        for issue in issues:
            if issue.code == "unsupported_time_granularity":
                parts.append(issue.message + " It cannot distinguish August or other months.")
            elif issue.code == "unsupported_activity_year":
                parts.append(issue.message + f" Please ask about {self.activity_year}.")
            elif issue.code == "unsupported_county":
                parts.append(issue.message + " Please ask about one of those counties.")
            else:
                parts.append(issue.message)
        return " ".join(parts)
