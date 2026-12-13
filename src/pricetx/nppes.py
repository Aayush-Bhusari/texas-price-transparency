"""Load the NPPES provider registry into a slim Parquet table, one row per NPI.

The 11.8 GB CSV is unzipped to a temporary folder, read in parallel by DuckDB, reduced to the columns the project
needs, then deleted. The primary taxonomy is the slot flagged 'Y' (slot 1 when none is flagged).
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any

import duckdb

log = logging.getLogger(__name__)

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
        member = next((n for n in zf.namelist() if MAIN_FILE.match(n)), None)
        if member is None:
            raise FileNotFoundError(f"{zip_path}: no npidata_pfile CSV inside")
        target = tmp_dir / member
        with zf.open(member) as src, target.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=1 << 20)
    return target


def build(zip_path: Path, out: Path, threads: int = 2, memory: str = "4GB") -> dict[str, Any]:
    """Write out (Parquet) and out.json (summary); return the summary."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = out.parent / "tmp_nppes"
    tmp_dir.mkdir(exist_ok=True)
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

        counts = con.execute(f"""
            SELECT count(*), count(DISTINCT npi), sum((state = 'TX')::INT),
                   sum((entity_type = 2)::INT), sum((taxonomy IS NULL)::INT)
            FROM '{out}'
        """).fetchone()
        keys = ["providers", "distinct_npis", "texas", "organizations", "missing_taxonomy"]
        summary = {
            **dict(zip(keys, counts or (), strict=True)),
            "source": zip_path.name,
            "seconds": {"unzip": round(t1 - t0), "load": round(t2 - t1)},
        }
        out.with_suffix(".json").write_text(json.dumps(summary, indent=2))
        return summary
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)  # never leave the 11.8 GB CSV behind
