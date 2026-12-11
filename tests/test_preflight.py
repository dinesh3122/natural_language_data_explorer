import pytest

from hmda_explorer.query.preflight import PreflightChecker
from hmda_explorer.schema import load_schema


def checker() -> PreflightChecker:
    return PreflightChecker(load_schema())


def test_preflight_refuses_unsupported_month_without_status_followup():
    result = checker().check(
        "how many exemptions were there in la county in in august"
    )

    assert result.decision == "refusal"
    assert result.reason_codes == ("unsupported_time_granularity",)
    assert "does not include an application month" in result.refusal_reason


def test_preflight_accepts_explicit_annual_field_question():
    result = checker().check(
        "How many debt-to-income ratio exemptions were there in Los Angeles County in 2024?"
    )

    assert result.decision == "proceed"
    assert result.reason_codes == ()
    assert result.refusal_reason is None


@pytest.mark.parametrize("period", ["in August", "during May", "in May 2024"])
def test_preflight_refuses_month_questions_even_with_a_specific_field(period):
    result = checker().check(f"How many debt-to-income ratio exemptions were there {period}?")
    assert result.decision == "refusal"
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

    assert result.decision == "refusal"
    assert result.reason_codes == ("unsupported_activity_year",)


@pytest.mark.parametrize("question", [
    "May I see the total applications?",
    "How many loans may qualify?",
    "How many loans had fees above $2019?",
    "Compare costs of USD 2019 and 2020 dollars.",
    "What amount was reported on application number 2021?",
])
def test_preflight_accepts_modal_verbs_and_monetary_quantities(question):
    assert checker().check(question).decision == "proceed"


def test_preflight_keeps_explicit_year_next_to_a_dollar_threshold():
    result = checker().check("In 2022 how many loans had costs above $2019?")
    assert result.decision == "refusal"
    assert "2022" in result.refusal_reason and "2019" not in result.refusal_reason


def test_preflight_checks_each_year_in_a_requested_period():
    result = checker().check("Compare 2024 and 2022 originations.")
    assert result.reason_codes == ("unsupported_activity_year",)
    assert "2022" in result.refusal_reason


def test_preflight_refuses_an_explicit_unsupported_county():
    result = checker().check("Count applications in Ventura County.")
    assert result.decision == "refusal"
    assert result.reason_codes == ("unsupported_county",)
    assert "Santa Barbara County" in result.refusal_reason
