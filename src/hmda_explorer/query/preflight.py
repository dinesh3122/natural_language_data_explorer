"""Deterministic dataset-capability and ambiguity checks before model calls."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from .preflight_rules import (
    AVERAGE_PATTERN,
    FIELD_ALIASES,
    MONTH_PATTERN,
    OUT_OF_SCOPE_COUNTY_ALIASES,
    STATUS_FIELD_LABELS,
    STATUS_PATTERN,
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
        companion_scope = catalog.manifest["companion_scope"]
        self.range_fields = set(companion_scope.get("range_fields", {}))
        self.status_fields = set(companion_scope.get("value_status_fields", ()))

    def check(self, question: str) -> PreflightResult:
        normalized = self._normalize(question)
        issues: list[PreflightIssue] = []
        self._add_issue(issues, self._activity_year_issue(normalized))
        self._add_issue(issues, self._county_scope_issue(normalized))
        self._add_issue(issues, self._time_granularity_issue(normalized))
        self._add_issue(issues, self._status_ambiguity_issue(normalized))
        self._add_issue(issues, self._range_issue(normalized))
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

    def _status_ambiguity_issue(self, question: str) -> PreflightIssue | None:
        if not STATUS_PATTERN.search(question):
            return None
        explicit_fields = self._explicit_fields(question)
        if explicit_fields:
            return None
        candidates = tuple(
            STATUS_FIELD_LABELS[field]
            for field in STATUS_FIELD_LABELS
            if field in self.status_fields
        )
        return PreflightIssue(
            code="ambiguous_status_field",
            message=(
                "The term 'exempt' does not identify a specific HMDA field."
                if re.search(r"\bexempt(?:ions)?\b", question)
                else "The status term does not identify a specific HMDA field."
            ),
            candidates=candidates,
        )

    def _range_issue(self, question: str) -> PreflightIssue | None:
        if not AVERAGE_PATTERN.search(question):
            return None
        explicit_fields = self._explicit_fields(question)
        ranged = tuple(
            field
            for field in explicit_fields
            if field in self.range_fields
        )
        if not ranged:
            return None
        labels = tuple(
            STATUS_FIELD_LABELS.get(field, field.replace("_", " "))
            for field in ranged
        )
        return PreflightIssue(
            code="range_interpretation_required",
            message="The requested field is published as a range, not an exact value.",
            candidates=labels,
        )

    def _explicit_fields(self, question: str) -> set[str]:
        fields: set[str] = set()
        for field in self.status_fields | self.range_fields:
            phrase = field.replace("_", " ").casefold()
            if phrase in question:
                fields.add(field)
            for alias in FIELD_ALIASES.get(field, ()):
                if alias.casefold() in question:
                    fields.add(field)
        return fields

    def _clarification(self, issues: list[PreflightIssue]) -> str:
        parts: list[str] = []
        for issue in issues:
            if issue.code == "ambiguous_status_field":
                choices = ", ".join(issue.candidates[:4])
                status_label = (
                    "exempt status"
                    if "exempt" in issue.message.casefold()
                    else "status"
                )
                parts.append(
                    f"Which HMDA field's {status_label} do you mean"
                    + (f": {choices}?" if choices else "?")
                )
            elif issue.code == "unsupported_time_granularity":
                parts.append(issue.message + " It cannot distinguish August or other months.")
            elif issue.code == "range_interpretation_required":
                parts.append(
                    issue.message
                    + " Please specify whether you want the published range, "
                    "its bounds, or another interpretation."
                )
            elif issue.code == "unsupported_activity_year":
                parts.append(issue.message + f" Please ask about {self.activity_year}.")
            elif issue.code == "unsupported_county":
                parts.append(issue.message + " Please ask about one of those counties.")
            else:
                parts.append(issue.message)
        return " ".join(parts)
