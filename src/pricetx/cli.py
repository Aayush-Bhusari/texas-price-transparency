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
    return parser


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
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
