from hmda_explorer.query.preflight import PreflightChecker
from hmda_explorer.schema import load_schema


def checker() -> PreflightChecker:
    return PreflightChecker(load_schema())


def test_preflight_clarifies_unsupported_month_without_status_followup():
    result = checker().check(
        "how many exemptions were there in la county in in august"
    )

    assert result.decision == "clarification"
    assert result.reason_codes == ("unsupported_time_granularity",)
    assert "which hmda field" not in result.clarification.lower()
    assert "does not include an application month" in result.clarification


def test_preflight_accepts_explicit_annual_field_question():
    result = checker().check(
        "How many debt-to-income ratio exemptions were there in Los Angeles County in 2024?"
    )

    assert result.decision == "proceed"
    assert result.reason_codes == ()
    assert result.clarification is None


def test_preflight_clarifies_month_questions_even_with_a_specific_field():
    result = checker().check(
        "How many debt-to-income ratio exemptions were there in August?"
    )

    assert result.decision == "clarification"
    assert result.reason_codes == ("unsupported_time_granularity",)


def test_preflight_allows_status_terms_without_explicit_field():
    result = checker().check("How many exemptions were there in Los Angeles County?")

    assert result.decision == "proceed"
    assert result.reason_codes == ()


def test_preflight_allows_range_average_for_provider_interpretation():
    result = checker().check("What was the average applicant age in 2024?")

    assert result.decision == "proceed"
    assert result.reason_codes == ()


def test_preflight_accepts_count_by_county():
    result = checker().check("How many applications were there by county?")

    assert result.decision == "proceed"


def test_preflight_reports_out_of_scope_year():
    result = checker().check("How many applications were there in 2023?")

    assert result.decision == "clarification"
    assert result.reason_codes == ("unsupported_activity_year",)
