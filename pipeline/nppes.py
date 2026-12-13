#!/usr/bin/env python3
"""Load the NPPES provider registry into a slim Parquet table, one row per NPI.

The 11.8 GB CSV is unzipped to a temporary file, read in parallel by DuckDB, reduced to the
columns the project needs, then deleted. The primary taxonomy is the slot flagged 'Y'
(falls back to slot 1 when none is flagged).

Usage: python -m pipeline.nppes data/raw/nppes_2026_11.zip
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import time
import zipfile
from pathlib import Path

import duckdb

log = logging.getLogger("nppes")

MAIN_FILE = re.compile(r"^npidata_pfile_\d{8}-\d{8}\.csv$")
TAXONOMY_SLOTS = 15


def primary_taxonomy_sql() -> str:
    whens = " ".join(
        f"""WHEN "Healthcare Provider Primary Taxonomy Switch_{i}" = 'Y' """
        f"""THEN "Healthcare Provider Taxonomy Code_{i}" """
        for i in range(1, TAXONOMY_SLOTS + 1)
    )
    return f"""CASE {whens} ELSE "Healthcare Provider Taxonomy Code_1" END"""


def unzip_main_csv(zip_path: Path, tmp_dir: Path) -> Path:
    """Copy the main registry CSV out of the zip in 1 MiB chunks."""
    with zipfile.ZipFile(zip_path) as zf:
        member = next(n for n in zf.namelist() if MAIN_FILE.match(n))
        target = tmp_dir / member
        with zf.open(member) as src, target.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=1 << 20)
    return target


def build(zip_path: Path, out: Path, threads: int, memory: str) -> dict:
    tmp_dir = out.parent / "tmp_nppes"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        t0 = time.perf_counter()
        csv_path = unzip_main_csv(zip_path, tmp_dir)
        t1 = time.perf_counter()
        log.info("unzipped %s in %.0fs", csv_path.name, t1 - t0)

        con = duckdb.connect()
        con.execute(f"SET threads = {threads}; SET memory_limit = '{memory}'")
        con.execute(f"""
            COPY (
              SELECT
                CAST("NPI" AS BIGINT) AS npi,
                CAST("Entity Type Code" AS TINYINT) AS entity_type,  -- 1 individual, 2 organization
                coalesce("Provider Organization Name (Legal Business Name)",
                         concat_ws(' ', "Provider First Name", "Provider Last Name (Legal Name)")) AS name,
                upper(trim("Provider Business Practice Location Address City Name")) AS city,
                upper(trim("Provider Business Practice Location Address State Name")) AS state,
                left("Provider Business Practice Location Address Postal Code", 5) AS zip5,
                {primary_taxonomy_sql()} AS taxonomy
              FROM read_csv('{csv_path}', header = true, all_varchar = true)
              WHERE "Entity Type Code" IN ('1', '2')  -- deactivated NPIs have no entity type
            ) TO '{out}' (FORMAT parquet, COMPRESSION zstd)
        """)
        t2 = time.perf_counter()

        summary = con.execute(f"""
            SELECT count(*) AS providers,
                   count(DISTINCT npi) AS distinct_npis,
                   sum((state = 'TX')::INT) AS texas,
                   sum((entity_type = 2)::INT) AS organizations,
                   sum((taxonomy IS NULL)::INT) AS missing_taxonomy
            FROM '{out}'
        """).fetchone()
        keys = ["providers", "distinct_npis", "texas", "organizations", "missing_taxonomy"]
        return {**dict(zip(keys, summary)), "source": zip_path.name,
                "seconds": {"unzip": round(t1 - t0), "load": round(t2 - t1)}}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)  # never leave the 11.8 GB CSV behind


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zip_path", type=Path)
    ap.add_argument("--out", type=Path, default=Path("data/reference/nppes_providers.parquet"))
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--memory", default="4GB")
    args = ap.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    summary = build(args.zip_path, args.out, args.threads, args.memory)
    (args.out.with_suffix(".json")).write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()