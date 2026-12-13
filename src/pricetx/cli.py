"""Command-line entry point: `pricetx <command>`. Run `pricetx --help` for the list."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

from pricetx.settings import Paths


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pricetx", description="BCBS Texas price transparency pipeline")
    parser.add_argument("--root", type=Path, help="project root (default: current directory or PRICETX_ROOT)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("extract", help="extract one gzipped in-network file")
    p.add_argument("path", type=Path)
    p.add_argument("--network", required=True, help="short network name, e.g. blue_choice_ppo")
    p.add_argument("--out", type=Path, help="output root (default: data/extracted)")
    p.add_argument("--force", action="store_true", help="re-extract even if already done")

    p = sub.add_parser("nppes", help="build the provider registry table from the NPPES zip")
    p.add_argument("zip_path", type=Path)
    p.add_argument("--out", type=Path, help="default: data/reference/nppes_providers.parquet")

    p = sub.add_parser("geo", help="build the ZIP to metro lookup")
    p.add_argument("--out", type=Path, help="default: data/reference/zip_metro.parquet")

    sub.add_parser("warehouse", help="build the DuckDB warehouse and run its checks")
    sub.add_parser("quality", help="hospital price vs Medicare star rating analysis")
    sub.add_parser("export", help="export JSON files for the website")
    sub.add_parser("audit", help="flag misleading price ranges (ties, thin data, extreme spread)")

    p = sub.add_parser("ask", help="ask the AI agent a question about the prices (needs Ollama running)")
    p.add_argument("question")
    p.add_argument("--json", action="store_true", help="print the full result as JSON")

    p = sub.add_parser("eval", help="score the AI agent on the 25 test questions (needs Ollama, about 30 minutes)")
    p.add_argument("--check", action="store_true", help="only look up the expected answers; no model needed")
    p.add_argument("--only", metavar="ID", help="run one question by id, for debugging (writes no files)")
    return parser


def _ask(paths: Paths, question: str, as_json: bool) -> None:
    from pricetx.agent.llm import LLMError, OllamaChat
    from pricetx.agent.loop import ask
    from pricetx.agent.tools import Toolbox

    model = OllamaChat()
    with Toolbox(paths.warehouse) as tools:
        try:
            result = ask(question, model, tools)
        except LLMError as exc:
            raise SystemExit(f"error: {exc}") from exc
    if as_json:
        print(json.dumps(result.to_dict(), indent=2))
        return
    steps = " -> ".join(
        f"{c.name}({', '.join(f'{k}={v!r}' for k, v in c.arguments.items())})" for c in result.tool_calls
    )
    if result.stopped != "answered":
        check = "NOT OK: the model never gave a final answer"
    elif result.grounding.ok:
        check = "every number was found in the tool results"
    else:
        check = "NOT OK: not found in the data: " + ", ".join(result.grounding.unsupported)
    if result.rejected:
        check += f" (first draft rewritten; it had {', '.join(result.rejected)})"
    load = sum(u.load_s for u in model.usage)
    reading = sum(u.prompt_s for u in model.usage)
    writing = sum(u.output_s for u in model.usage)
    tokens_in = sum(u.prompt_tokens for u in model.usage)
    tokens_out = sum(u.output_tokens for u in model.usage)
    other = max(0.0, result.seconds - load - reading - writing)
    print(f"{result.answer}\n")
    print(f"tools:  {steps or 'none'}")
    print(f"check:  {check}")
    print(f"time:   {result.seconds:.1f}s over {result.model_calls} model calls")
    print(
        f"        loading {load:.1f}s, reading {tokens_in} tokens {reading:.1f}s, "
        f"writing {tokens_out} tokens {writing:.1f}s, tools and other {other:.1f}s"
    )


def _eval(paths: Paths, check_only: bool, only: str | None) -> None:
    from pricetx.agent import evaluate

    try:
        if check_only:
            for qid, kind, value in evaluate.check(paths):
                print(f"{kind:17} {qid:45} {value}")
            return

        from pricetx.agent.llm import LLMError, OllamaChat
        from pricetx.agent.tools import Toolbox

        with Toolbox(paths.warehouse) as tools:
            try:
                report = evaluate.run(paths, OllamaChat(), tools, only=only, progress=lambda s: print(s, flush=True))
            except LLMError as exc:
                raise SystemExit(f"error: {exc}") from exc
    except evaluate.EvalSetupError as exc:
        raise SystemExit(f"eval setup error: {exc}") from exc

    if only:
        row = report["results"][0]
        print(f"\n{row['answer']}\n\ntools: {[c['name'] for c in row['tool_calls']]}")
    keys = ("questions", "passed", "pass_rate", "meets_threshold", "median_seconds", "rewrites")
    print(json.dumps({k: report[k] for k in keys}, indent=2))


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    paths = Paths(args.root.resolve()) if args.root else Paths()
    result: Any

    # Imports are local so each command loads only what it needs.
    if args.command == "extract":
        from pricetx import extract

        result = extract.run(args.path, args.network, paths.codes, args.out or paths.extracted, args.force)
    elif args.command == "nppes":
        from pricetx import nppes

        result = nppes.build(args.zip_path, args.out or paths.reference / "nppes_providers.parquet")
    elif args.command == "geo":
        from pricetx import geo

        result = geo.build(
            paths.raw / "zcta_county_2020.txt",
            paths.raw / "cbsa_delineation_2023.xlsx",
            paths.reference / "nppes_providers.parquet",
            args.out or paths.reference / "zip_metro.parquet",
        )
    elif args.command == "warehouse":
        from pricetx import warehouse

        print(json.dumps(warehouse.build(paths), indent=2))
        print(warehouse.headline(paths))
        return
    elif args.command == "quality":
        from pricetx import quality

        summary = quality.analyze(paths)
        keys = ("coverage", "correlation_single_hospital", "correlation_all_rated_avg", "correlation_within_metro")
        result = {k: summary[k] for k in keys}
    elif args.command == "export":
        from pricetx import export

        result = export.export(paths)
    elif args.command == "audit":
        from pricetx import audit

        result = audit.audit(paths)
    elif args.command == "ask":
        _ask(paths, args.question, args.json)
        return
    elif args.command == "eval":
        _eval(paths, args.check, args.only)
        return
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
