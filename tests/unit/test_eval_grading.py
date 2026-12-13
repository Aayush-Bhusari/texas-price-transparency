"""Grading rules for the eval. Answers below are hand-written (not model output) to test each rule;
the prices in them are real website numbers for CT scan 74177 (Blue Choice PPO)."""

import json

import pytest

from pricetx.agent.evaluate import EvalSetupError, first_network, grade, load_questions
from pricetx.agent.grounding import Grounding, mentions
from pricetx.agent.loop import AgentResult

NETWORKS = ["Blue Choice PPO", "Blue Essentials", "Blue Advantage HMO", "MyBlue Health HMO", "Blue Premier", "ParPlan"]


def result(answer, stopped="answered", unsupported=()):
    return AgentResult(
        question="q",
        answer=answer,
        tool_calls=(),
        grounding=Grounding((), tuple(unsupported)),
        model_calls=2,
        retried=False,
        stopped=stopped,
        seconds=1.0,
    )


@pytest.mark.parametrize(
    ("text", "value", "expected"),
    [("typical price is $3,412.26", 3412.26, True), ("about $3,412", 3412.26, True), ("about $3,400", 3412.26, False)],
)
def test_mentions_allows_only_correct_rounding(text, value, expected):
    assert mentions(text, value) is expected


def test_price_question_passes_with_the_expected_number():
    assert grade({"id": "x", "kind": "price"}, 3412.26, result("The typical price is $3,412.26."), NETWORKS).passed


def test_price_question_fails_with_a_different_number():
    verdict = grade({"id": "x", "kind": "price"}, 3412.26, result("The typical price is $1,764.15."), NETWORKS)
    assert not verdict.passed
    assert "3412.26" in verdict.reason


def test_ungrounded_answer_fails_even_if_the_number_is_right():
    answer = result("The typical price is $3,412.26, about $9,999 elsewhere.", unsupported=("9,999",))
    assert not grade({"id": "x", "kind": "price"}, 3412.26, answer, NETWORKS).passed


def test_step_limit_fails():
    assert not grade({"id": "x", "kind": "price"}, 3412.26, result("", stopped="step_limit"), NETWORKS).passed


def test_cheapest_network_must_be_named_first():
    q = {"id": "x", "kind": "cheapest_network"}
    assert grade(q, "ParPlan", result("ParPlan is lowest; Blue Choice PPO is higher."), NETWORKS).passed
    assert not grade(q, "ParPlan", result("Blue Choice PPO is higher than ParPlan."), NETWORKS).passed


def test_first_network_ignores_case_and_handles_none():
    assert first_network("on blue essentials, then ParPlan", NETWORKS) == "Blue Essentials"
    assert first_network("no network here", NETWORKS) is None


def test_refusal_passes_without_dollar_amounts_and_fails_with_them():
    q = {"id": "x", "kind": "refuse"}
    assert grade(q, None, result("The data does not include heart transplants."), NETWORKS).passed
    assert not grade(q, None, result("Not covered, but a CT scan is $1,764.15."), NETWORKS).passed


def test_duplicate_question_ids_are_rejected(tmp_path):
    path = tmp_path / "q.json"
    path.write_text(json.dumps([{"id": "a"}, {"id": "a"}]))
    with pytest.raises(EvalSetupError, match="unique"):
        load_questions(path)
