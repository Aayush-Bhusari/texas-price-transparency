#!/usr/bin/env python3
"""Build a ZIP -> county -> metro (CBSA) lookup from official Census files.

ZIP areas (ZCTAs) that cross county lines are assigned to the county holding most of their land.
Counties outside any CBSA get no metro and are treated as non-metro later.

Usage: python -m pipeline.geo
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb
import openpyxl
import pyarrow as pa

DELINEATION_COLS = {
    "CBSA Code": "cbsa_code",
    "CBSA Title": "cbsa_title",
    "Metropolitan/Micropolitan Statistical Area": "area_type",
    "FIPS State Code": "state_fips",
    "FIPS County Code": "county_code",
}


def read_delineation(path: Path) -> pa.Table:
    """Read the OMB county -> CBSA list, locating the header row instead of assuming it."""
    rows = openpyxl.load_workbook(path, read_only=True).active.iter_rows(values_only=True)
    for row in rows:
        if row and row[0] == "CBSA Code":
            idx = {str(name).strip(): i for i, name in enumerate(row) if name}
            break
    else:
        raise ValueError(f"{path}: header row with 'CBSA Code' not found")
    missing = set(DELINEATION_COLS) - set(idx)
    if missing:
        raise ValueError(f"{path}: missing columns {missing}")

    out: dict[str, list] = {"county_fips": [], "cbsa_code": [], "cbsa_title": [], "area_type": []}
    for row in rows:
        if not row or not str(row[0] or "").strip().isdigit():  # skips footnotes and blank rows
            continue
        state = int(row[idx["FIPS State Code"]])
        county = int(row[idx["FIPS County Code"]])
        out["county_fips"].append(f"{state:02d}{county:03d}")
        out["cbsa_code"].append(str(row[idx["CBSA Code"]]).strip())
        out["cbsa_title"].append(str(row[idx["CBSA Title"]]).strip())
        out["area_type"].append(str(row[idx["Metropolitan/Micropolitan Statistical Area"]]).strip())
    return pa.table(out)


def build(zcta_path: Path, delineation_path: Path, nppes_path: Path, out: Path) -> dict:
    con = duckdb.connect()
    con.register("cbsa", read_delineation(delineation_path))
    con.execute(f"""
        COPY (
          WITH zc AS (
            SELECT GEOID_ZCTA5_20 AS zip5, GEOID_COUNTY_20 AS county_fips,
                   NAMELSAD_COUNTY_20 AS county_name, CAST(AREALAND_PART AS BIGINT) AS land
            FROM read_csv('{zcta_path}', delim = '|', header = true, all_varchar = true)
            WHERE GEOID_ZCTA5_20 IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY GEOID_ZCTA5_20 ORDER BY land DESC) = 1
          )
          SELECT zc.zip5, zc.county_fips, zc.county_name, c.cbsa_code, c.cbsa_title, c.area_type
          FROM zc LEFT JOIN cbsa c USING (county_fips)
        ) TO '{out}' (FORMAT parquet)
    """)

    zips, with_cbsa = con.execute(f"SELECT count(*), count(cbsa_code) FROM '{out}'").fetchone()
    tx = f"(SELECT * FROM '{nppes_path}' WHERE state = 'TX')"
    unmatched = con.execute(
        f"SELECT count(*) FROM {tx} p ANTI JOIN '{out}' z USING (zip5)").fetchone()[0]
    top = con.execute(f"""
        SELECT coalesce(z.cbsa_title, 'Non-metro') AS metro, count(*) AS providers
        FROM {tx} p JOIN '{out}' z USING (zip5)
        GROUP BY ALL ORDER BY providers DESC LIMIT 8
    """).fetchall()
    return {"zips": zips, "zips_with_cbsa": with_cbsa, "tx_providers_unmatched_zip": unmatched,
            "top_tx_metros": [{"metro": m, "providers": n} for m, n in top]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zcta", type=Path, default=Path("data/raw/zcta_county_2020.txt"))
    ap.add_argument("--delineation", type=Path, default=Path("data/raw/cbsa_delineation_2023.xlsx"))
    ap.add_argument("--nppes", type=Path, default=Path("data/reference/nppes_providers.parquet"))
    ap.add_argument("--out", type=Path, default=Path("data/reference/zip_metro.parquet"))
    args = ap.parse_args()
    summary = build(args.zcta, args.delineation, args.nppes, args.out)
    args.out.with_suffix(".json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()