"""Check that every number in an agent answer comes from evidence the agent was given.

Evidence is the user's question plus the raw text of every tool result. A number in
the answer counts as supported when it equals an evidence number after correct
rounding to the precision the answer shows ($1,764 is fine for 1764.15, $1,765 is not).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

# Digits not glued to a letter, digit, dot or comma on the left, so labels like p10 are skipped.
_NUMBER = re.compile(r"(?<![A-Za-z0-9_.,])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
# "1. " or "- 2) " at the start of a line is list numbering, not a claim.
_LIST_MARKER = re.compile(r"^[ \t]*(?:[-*][ \t]+)?\d+[.)][ \t]+", re.MULTILINE)


@dataclass(frozen=True)
class Grounding:
    supported: tuple[str, ...]
    unsupported: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.unsupported


def find_numbers(text: str) -> list[str]:
    return _NUMBER.findall(text)


def _value(token: str) -> Decimal:
    return Decimal(token.replace(",", ""))


def _is_supported(token: str, known: set[Decimal]) -> bool:
    value = _value(token)
    decimals = len(token.partition(".")[2])
    tolerance = Decimal(5).scaleb(-(decimals + 1))
    return any(abs(value - k) <= tolerance for k in known)


def check(answer: str, evidence: Iterable[str]) -> Grounding:
    known = {_value(t) for text in evidence for t in find_numbers(text)}
    tokens = list(dict.fromkeys(find_numbers(_LIST_MARKER.sub("", answer))))
    supported = tuple(t for t in tokens if _is_supported(t, known))
    unsupported = tuple(t for t in tokens if not _is_supported(t, known))
    return Grounding(supported, unsupported)


def mentions(text: str, value: float) -> bool:
    """True when some number in the text equals value after correct rounding."""
    target = {Decimal(str(value))}
    return any(_is_supported(t, target) for t in find_numbers(_LIST_MARKER.sub("", text)))
