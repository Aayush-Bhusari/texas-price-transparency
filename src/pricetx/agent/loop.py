"""The agent loop: ask the model, run the tools it asks for, and check the final answer's numbers.

1. The model gets the question and the tool descriptions.
2. While it asks for tools, run them and send the results back (up to MAX_STEPS model calls).
3. When it answers, every number must come from the question or a tool result (grounding.check).
   If not, the model gets one chance to rewrite; if it still invents numbers the result is marked not ok.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from pricetx.agent.grounding import Grounding, check
from pricetx.agent.llm import ChatModel

MAX_STEPS = 6

SYSTEM_PROMPT = """You answer questions about negotiated prices in BCBS Texas in-network rate files.

Rules:
- Always use the tools. Never answer a price question from memory.
- Use find_procedure to turn words into a code, then price_stats. Use run_sql only when those cannot answer.
- Only state numbers that appear in tool results, copied exactly or rounded. Do not calculate new numbers.
- If a tool returns an error or not enough data, say plainly that the data does not answer the question.
- If run_sql finds nothing, a filter value is usually wrong: read the note and query again before saying none exist.
- If asked about another insurer, a procedure not in the data, or a place outside Texas, say the data does not
  cover it. Do not offer other prices instead.
- Explain prices in plain words with dollar signs: p50 is the typical (median) price, p10 the low end and
  p90 the high end. Say how many providers the range is based on and who was included.
- If the result has a hospital vs cheaper-setting comparison, mention it in one sentence and say it is statewide.
- These are rates the insurer pays providers, not what a patient pays out of pocket. Say so once.
- Use network names as people say them (for example Blue Choice PPO), not internal ids.
- End every answer with one line starting with "Source:" that copies the source text from the tool result.
- Keep answers short and in plain English, without headings or bullet lists of raw statistics."""

RETRY_PROMPT = (
    "These numbers in your answer are not in any tool result: {numbers}. "
    "Rewrite the answer using only numbers from the tool results, or call a tool to get them."
)


class Tools(Protocol):
    def specs(self) -> list[dict[str, Any]]: ...

    def call(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]
    result: dict[str, Any]


@dataclass(frozen=True)
class AgentResult:
    question: str
    answer: str
    tool_calls: tuple[ToolCall, ...]
    grounding: Grounding
    model_calls: int
    retried: bool
    stopped: str  # "answered" or "step_limit"
    seconds: float
    rejected: tuple[str, ...] = ()  # numbers in a first draft that were not in the data

    @property
    def ok(self) -> bool:
        return self.stopped == "answered" and bool(self.answer) and self.grounding.ok

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "answer": self.answer,
            "ok": self.ok,
            "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in self.tool_calls],
            "unsupported_numbers": list(self.grounding.unsupported),
            "model_calls": self.model_calls,
            "retried": self.retried,
            "rejected_numbers": list(self.rejected),
            "stopped": self.stopped,
            "seconds": round(self.seconds, 1),
        }


def _arguments(raw: Any) -> dict[str, Any] | None:
    """Ollama sends a dict; some servers send a JSON string. Anything else is unusable."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return None
    return raw if isinstance(raw, dict) else None


def ask(question: str, model: ChatModel, tools: Tools, max_steps: int = MAX_STEPS) -> AgentResult:
    start = time.monotonic()
    specs = tools.specs()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    calls: list[ToolCall] = []
    retried = False
    rejected: tuple[str, ...] = ()
    answer = ""
    grounding = check("", [])

    def finish(stopped: str, model_calls: int) -> AgentResult:
        return AgentResult(
            question=question,
            answer=answer,
            tool_calls=tuple(calls),
            grounding=grounding,
            model_calls=model_calls,
            retried=retried,
            stopped=stopped,
            seconds=time.monotonic() - start,
            rejected=rejected,
        )

    for step in range(1, max_steps + 1):
        message = model.chat(messages, specs)
        messages.append(message)
        requested = message.get("tool_calls") or []

        if requested:
            for request in requested:
                function = request.get("function") or {}
                name = str(function.get("name", ""))
                arguments = _arguments(function.get("arguments"))
                result = (
                    tools.call(name, arguments)
                    if arguments is not None
                    else {"error": "tool arguments must be a JSON object"}
                )
                calls.append(ToolCall(name, arguments or {}, result))
                messages.append({"role": "tool", "tool_name": name, "content": json.dumps(result)})
            continue

        answer = str(message.get("content") or "").strip()
        grounding = check(answer, [question, *(json.dumps(c.result) for c in calls)])
        if grounding.ok or retried or step == max_steps:
            return finish("answered", step)
        retried = True
        rejected = grounding.unsupported
        messages.append({"role": "user", "content": RETRY_PROMPT.format(numbers=", ".join(grounding.unsupported))})

    return finish("step_limit", max_steps)
