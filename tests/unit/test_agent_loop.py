"""Agent loop and model client, tested without a real model so they also run on GitHub.

SCRIPTED TEST DOUBLES (not findings): ScriptedModel plays back hand-written model replies,
CannedTools returns one hand-written tool result, and the Ollama test uses made-up timing numbers.
The prices inside are real (CT scan 74177, Blue Choice PPO, snapshot 2026-11-16), but the replies
are made up to exercise the loop's code paths. The real model is tested by `pricetx eval` on the VM.
"""

import io
import json
import urllib.error
import urllib.request

import pytest

from pricetx.agent.llm import CONTEXT_TOKENS, LLMError, OllamaChat, Usage
from pricetx.agent.loop import RETRY_PROMPT, ask

QUESTION = "What is the median price for a CT of the abdomen and pelvis in Blue Choice PPO?"
CT_RESULT = {
    "prices": [{"network": "blue_choice_ppo", "network_name": "Blue Choice PPO", "p50": 1764.15}],
    "source": "BCBS Texas in-network rate files (Transparency in Coverage), snapshot 2026-11-16",
}
GOOD_ANSWER = "The median is $1,764.15.\nSource: " + CT_RESULT["source"]


def tool_call(name, arguments):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def reply(text):
    return {"role": "assistant", "content": text}


class ScriptedModel:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []

    def chat(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        return self.replies.pop(0)


class CannedTools:
    def __init__(self):
        self.calls = []

    def specs(self):
        return [{"type": "function", "function": {"name": "price_stats"}}]

    def call(self, name, arguments):
        self.calls.append((name, arguments))
        return CT_RESULT if name == "price_stats" else {"error": f"unknown tool {name!r}"}


def test_tool_result_goes_back_to_the_model_and_grounded_answer_is_ok():
    arguments = {"code": "74177", "network": "blue_choice_ppo"}
    model = ScriptedModel(tool_call("price_stats", arguments), reply(GOOD_ANSWER))
    tools = CannedTools()
    result = ask(QUESTION, model, tools)
    assert result.ok
    assert result.answer == GOOD_ANSWER
    assert tools.calls == [("price_stats", arguments)]
    sent_back = model.seen[1][-1]
    assert sent_back["role"] == "tool"
    assert json.loads(sent_back["content"]) == CT_RESULT
    assert (result.model_calls, result.retried, result.stopped) == (2, False, "answered")


def test_invented_number_gets_one_rewrite():
    model = ScriptedModel(
        tool_call("price_stats", {"code": "74177"}), reply("The median is $1,900.00."), reply(GOOD_ANSWER)
    )
    result = ask(QUESTION, model, CannedTools())
    assert result.ok
    assert result.retried
    assert result.rejected == ("1,900.00",)
    assert model.seen[2][-1] == {"role": "user", "content": RETRY_PROMPT.format(numbers="1,900.00")}


def test_invented_number_twice_is_not_ok():
    model = ScriptedModel(
        tool_call("price_stats", {"code": "74177"}), reply("The median is $1,900.00."), reply("Roughly $2,000.")
    )
    result = ask(QUESTION, model, CannedTools())
    assert not result.ok
    assert result.grounding.unsupported == ("2,000",)


def test_answer_without_any_tool_call_cannot_contain_prices():
    result = ask(QUESTION, ScriptedModel(reply("About $1,500."), reply("About $1,500.")), CannedTools())
    assert not result.ok
    assert result.tool_calls == ()


def test_arguments_sent_as_a_json_string_are_accepted():
    model = ScriptedModel(tool_call("price_stats", '{"code": "74177"}'), reply(GOOD_ANSWER))
    tools = CannedTools()
    assert ask(QUESTION, model, tools).ok
    assert tools.calls == [("price_stats", {"code": "74177"})]


def test_unreadable_arguments_become_an_error_the_model_sees():
    model = ScriptedModel(tool_call("price_stats", "not json"), reply("I could not get that data."))
    tools = CannedTools()
    result = ask(QUESTION, model, tools)
    assert tools.calls == []
    assert "JSON object" in json.loads(model.seen[1][-1]["content"])["error"]
    assert result.ok


def test_step_limit_stops_a_model_that_never_answers():
    model = ScriptedModel(*[tool_call("price_stats", {"code": "74177"})] * 3)
    result = ask(QUESTION, model, CannedTools(), max_steps=3)
    assert not result.ok
    assert result.stopped == "step_limit"
    assert len(result.tool_calls) == 3


def test_ollama_request_has_the_settings_we_rely_on(monkeypatch):
    sent = {}

    def fake_urlopen(request, timeout):
        sent.update(json.loads(request.data), url=request.full_url)
        timing = {"load_duration": 2e9, "prompt_eval_count": 900, "prompt_eval_duration": 3e9, "eval_count": 40}
        return io.BytesIO(json.dumps({"message": reply("hi"), **timing, "eval_duration": 1e9}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    client = OllamaChat(model="m", url="http://localhost:11434/api/chat")
    assert client.chat([{"role": "user"}], []) == reply("hi")
    assert (sent["model"], sent["stream"], sent["think"], sent["keep_alive"]) == ("m", False, False, "30m")
    assert sent["options"] == {"temperature": 0, "num_ctx": CONTEXT_TOKENS}
    assert client.usage == [Usage(load_s=2.0, prompt_tokens=900, prompt_s=3.0, output_tokens=40, output_s=1.0)]


def test_ollama_down_gives_a_clear_error(monkeypatch):
    def refuse(request, timeout):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    with pytest.raises(LLMError, match="is Ollama running"):
        OllamaChat(url="http://localhost:1/api/chat").chat([], [])
