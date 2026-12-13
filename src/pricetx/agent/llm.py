"""Minimal chat client for a local Ollama server, standard library only.

Any object with the same chat() method can stand in for it (the agent loop only needs that one method),
which is how the tests run on GitHub without a model.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol

DEFAULT_MODEL = "gemma4:26b-a4b-it-qat"
DEFAULT_URL = "http://localhost:11434/api/chat"
CONTEXT_TOKENS = 8192  # set explicitly: Ollama silently cuts prompts that exceed its default window
_NS = 1e9


class LLMError(RuntimeError):
    """The model server could not be reached or sent something unusable."""


class ChatModel(Protocol):
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        """Send the conversation so far and return the model's next message."""
        ...


@dataclass(frozen=True)
class Usage:
    """Where the time went in one model call (Ollama reports durations in nanoseconds)."""

    load_s: float
    prompt_tokens: int
    prompt_s: float
    output_tokens: int
    output_s: float

    @classmethod
    def from_reply(cls, reply: dict[str, Any]) -> Usage:
        return cls(
            load_s=reply.get("load_duration", 0) / _NS,
            prompt_tokens=reply.get("prompt_eval_count", 0),
            prompt_s=reply.get("prompt_eval_duration", 0) / _NS,
            output_tokens=reply.get("eval_count", 0),
            output_s=reply.get("eval_duration", 0) / _NS,
        )


@dataclass
class OllamaChat:
    model: str = field(default_factory=lambda: os.environ.get("PRICETX_MODEL", DEFAULT_MODEL))
    url: str = field(default_factory=lambda: os.environ.get("PRICETX_OLLAMA_URL", DEFAULT_URL))
    timeout: float = 600.0
    keep_alive: str = "30m"
    usage: list[Usage] = field(default_factory=list)

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        body = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "stream": False,
            "think": False,  # no hidden reasoning pass: about 15x faster for tool calling
            "keep_alive": self.keep_alive,  # keep the model in memory between questions
            # temperature 0: same question, same answer, which a fair eval needs
            "options": {"temperature": 0, "num_ctx": CONTEXT_TOKENS},
        }
        request = urllib.request.Request(
            self.url, json.dumps(body).encode(), {"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                reply = json.load(response)
        except urllib.error.HTTPError as exc:
            raise LLMError(f"model server returned {exc.code}: {exc.read().decode(errors='replace')[:300]}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise LLMError(f"cannot reach the model server at {self.url}; is Ollama running? ({exc})") from exc
        message = reply.get("message")
        if not isinstance(message, dict):
            raise LLMError(f"unexpected reply from the model server: {str(reply)[:300]}")
        self.usage.append(Usage.from_reply(reply))
        return message
