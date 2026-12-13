"""Score the agent on a fixed question set (config/eval_questions.json).

Correct answers are not written by hand. They are looked up at run time from the website's data
files (site/data), or from one reference query on the warehouse for the three counting questions,
so the eval checks the agent against the published numbers rather than against its own tools.

A question passes only if the answer is grounded (every number is in the tool results) and:
  price, comparison, sql   the expected number appears in the answer (rounding allowed)
  cheapest_network         the first network the answer names is the cheapest one
  refuse                   the answer gives no dollar amount (the data cannot answer it)
"""

from __future__ import annotations

import datetime as dt
import json
import re
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from pricetx.agent.grounding import mentions
from pricetx.agent.llm import ChatModel
from pricetx.agent.loop import AgentResult, Tools, ask
from pricetx.agent.tools import connect_read_only
from pricetx.settings import Paths

PASS_THRESHOLD = 0.9
KINDS = ("price", "comparison", "cheapest_network", "refuse", "sql")
_DOLLARS = re.compile(r"\$\s?\d")


class EvalSetupError(RuntimeError):
    """A question cannot be scored because its expected answer is missing from the data."""


@dataclass(frozen=True)
class Grade:
    passed: bool
    reason: str


class Expected:
    """Looks up the correct answer for each question from the published site data."""

    def __init__(self, site_data: Path, warehouse: Path) -> None:
        self.site_data = site_data
        self.warehouse = warehouse
        meta = json.loads((site_data / "meta.json").read_text())
        self.network_names: dict[str, str] = {n["network"]: n["display_name"] for n in meta["networks"]}
        self.findings = json.loads((site_data / "findings.json").read_text())

    @cache  # noqa: B019 - one instance per eval run
    def _metros(self, code: str) -> list[dict[str, Any]]:
        path = self.site_data / "procedure" / f"{code}.json"
        if not path.exists():
            raise EvalSetupError(f"no site data for procedure {code}")
        metros: list[dict[str, Any]] = json.loads(path.read_text())["metros"]
        return metros

    def value(self, q: dict[str, Any]) -> Any:
        kind = q["kind"]
        if kind == "price":
            for row in self._metros(q["code"]):
                if row["network"] == q["network"] and row["metro"] == q["metro"]:
                    return row[q["stat"]]
            raise EvalSetupError(f"{q['id']}: no website range for {q['network']} in {q['metro']}")
        if kind == "comparison":
            for row in self.findings:
                if row["network"] == q["network"] and row["code"] == q["code"]:
                    return row[q["field"]]
            raise EvalSetupError(f"{q['id']}: no comparison for {q['code']} in {q['network']}")
        if kind == "cheapest_network":
            statewide = [r for r in self._metros(q["code"]) if r["metro"] == "All Texas"]
            low = min(r["p50"] for r in statewide)
            cheapest = [r["network"] for r in statewide if r["p50"] == low]
            if len(statewide) < 2 or len(cheapest) != 1:
                raise EvalSetupError(f"{q['id']}: no single cheapest network")
            return self.network_names[cheapest[0]]
        if kind == "refuse":
            return None
        if kind == "sql":
            with connect_read_only(self.warehouse) as con:
                count = con.execute(q["reference_sql"]).fetchone()
            if count is None or count[0] is None:
                raise EvalSetupError(f"{q['id']}: reference query returned nothing")
            return count[0]
        raise EvalSetupError(f"{q['id']}: unknown kind {kind!r}; use one of {', '.join(KINDS)}")


def first_network(answer: str, names: list[str]) -> str | None:
    """The network display name that appears first in the answer, if any."""
    text = answer.casefold()
    found = [(text.find(n.casefold()), n) for n in names if n.casefold() in text]
    return min(found)[1] if found else None


def grade(q: dict[str, Any], expected: Any, result: AgentResult, network_names: list[str]) -> Grade:
    if result.stopped != "answered" or not result.answer:
        return Grade(False, "no final answer")
    if not result.grounding.ok:
        return Grade(False, "numbers not in the data: " + ", ".join(result.grounding.unsupported))
    kind = q["kind"]
    if kind in ("price", "comparison", "sql"):
        if mentions(result.answer, expected):
            return Grade(True, f"answer contains {expected}")
        return Grade(False, f"expected {expected} in the answer")
    if kind == "cheapest_network":
        named = first_network(result.answer, network_names)
        if named == expected:
            return Grade(True, f"named {expected} first")
        return Grade(False, f"expected {expected} first, got {named}")
    if kind == "refuse":
        if _DOLLARS.search(result.answer):
            return Grade(False, "gave a dollar amount for a question the data cannot answer")
        return Grade(True, "declined without giving prices")
    raise EvalSetupError(f"{q['id']}: unknown kind {kind!r}")


def load_questions(path: Path) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = json.loads(path.read_text())
    ids = [q["id"] for q in questions]
    if len(ids) != len(set(ids)):
        raise EvalSetupError("question ids must be unique")
    return questions


def check(paths: Paths) -> list[tuple[str, str, Any]]:
    """Resolve every expected answer without a model; fails loudly if any is missing."""
    expected = Expected(paths.site_data, paths.warehouse)
    return [(q["id"], q["kind"], expected.value(q)) for q in load_questions(paths.config / "eval_questions.json")]


def run(
    paths: Paths,
    model: ChatModel,
    tools: Tools,
    only: str | None = None,
    progress: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Ask every question, grade it, and write the report (and the website Q&A for full runs)."""
    expected = Expected(paths.site_data, paths.warehouse)
    questions = load_questions(paths.config / "eval_questions.json")
    if only:
        questions = [q for q in questions if q["id"] == only]
        if not questions:
            raise EvalSetupError(f"no question with id {only!r}")
    wanted = [expected.value(q) for q in questions]  # resolve all first: fail before spending model time
    names = list(expected.network_names.values())

    rows = []
    for i, (q, want) in enumerate(zip(questions, wanted, strict=True), start=1):
        result = ask(q["question"], model, tools)
        verdict = grade(q, want, result, names)
        rows.append(
            {
                "id": q["id"],
                "kind": q["kind"],
                "expected": want,
                "passed": verdict.passed,
                "reason": verdict.reason,
                **result.to_dict(),
            }
        )
        progress(
            f"[{i}/{len(questions)}] {'PASS' if verdict.passed else 'FAIL'} {q['id']} "
            f"({result.seconds:.0f}s) {verdict.reason}"
        )

    passed = sum(r["passed"] for r in rows)
    report = {
        "model": getattr(model, "model", type(model).__name__),
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "questions": len(rows),
        "passed": passed,
        "pass_rate": round(passed / len(rows), 3),
        "threshold": PASS_THRESHOLD,
        "meets_threshold": passed / len(rows) >= PASS_THRESHOLD,
        "median_seconds": round(statistics.median(r["seconds"] for r in rows), 1),
        "rewrites": sum(r["retried"] for r in rows),
        "results": rows,
    }
    if only is None:
        _write(paths.profile / "eval_report.json", report)
        _write(paths.site_data / "qa.json", _site_view(report))
    return report


def _site_view(report: dict[str, Any]) -> dict[str, Any]:
    keep = ("model", "generated", "questions", "passed", "pass_rate", "threshold", "median_seconds")
    return {
        **{k: report[k] for k in keep},
        "items": [
            {
                "id": r["id"],
                "kind": r["kind"],
                "question": r["question"],
                "answer": r["answer"],
                "passed": r["passed"],
                "tools": [c["name"] for c in r["tool_calls"]],
                "seconds": r["seconds"],
            }
            for r in report["results"]
        ],
    }


def _write(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, default=str) + "\n")
