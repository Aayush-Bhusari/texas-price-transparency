"""Grounding check: every number in an answer must come from tool results or the question.

Inputs are short text strings built from the real CT scan (74177) result for Blue Choice PPO
and the real answer Gemma gave in the two-turn test on 2026-12-13.
"""

import pytest

from pricetx.agent.grounding import check, find_numbers

QUESTION = "What is the median negotiated price for procedure code 74177 in network blue_choice_ppo?"
TOOL_RESULT = '{"p50": 1764.15, "source": "BCBS Texas in-network file, Blue Choice PPO, snapshot 2026-11-16"}'
EVIDENCE = [QUESTION, TOOL_RESULT]
GEMMA_ANSWER = (
    "The median negotiated price for procedure code 74177 in the `blue_choice_ppo` network is $1,764.15.\n\n"
    "**Source:** BCBS Texas in-network file, Blue Choice PPO, snapshot 2026-11-16."
)


def test_finds_prices_with_thousands_separators_and_skips_labels():
    assert find_numbers("p10 is $260.76 and p90 is $1,764.15.") == ["260.76", "1,764.15"]


def test_dates_split_the_same_way_on_both_sides():
    assert find_numbers("snapshot 2026-11-16") == ["2026", "11", "16"]


def test_real_gemma_answer_is_grounded():
    result = check(GEMMA_ANSWER, EVIDENCE)
    assert result.ok
    assert result.unsupported == ()


def test_invented_price_is_caught():
    result = check(GEMMA_ANSWER.replace("1,764.15", "1,900.00"), EVIDENCE)
    assert not result.ok
    assert result.unsupported == ("1,900.00",)


@pytest.mark.parametrize(
    ("shown", "ok"),
    [("$1,764", True), ("$1,764.2", True), ("$1,765", False), ("$1,764.3", False)],
)
def test_rounding_is_allowed_but_only_correct_rounding(shown, ok):
    assert check(f"The median is {shown}.", EVIDENCE).ok is ok


def test_numbered_list_markers_are_not_treated_as_claims():
    answer = "1. Median: $1,764.15\n2. Source snapshot: 2026-11-16"
    assert check(answer, EVIDENCE).ok


def test_answer_without_numbers_is_grounded():
    result = check("I could not find that procedure in the data.", EVIDENCE)
    assert result.ok
    assert result.supported == ()
