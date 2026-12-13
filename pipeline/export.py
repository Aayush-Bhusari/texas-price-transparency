#!/usr/bin/env python3
"""Export small JSON files for the static site (GitHub Pages) from the warehouse.

Writes site/data/meta.json, procedures.json, findings.json, quality.json and procedure/<code>.json.
Ranges and price lists include only settings that normally perform each kind of service.
Lowest/highest lists are grouped by price, because many providers share one fee-schedule price.

Usage: python -m pipeline.export   (run pipeline.hospital_quality first for quality.json)
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
from pathlib import Path

import duckdb

SETTING = "CASE WHEN p.billing_code_type = 'MS-DRG' THEN 'inpatient' ELSE 'outpatient' END"
MIN_RANGE = 10        # businesses needed to show a price range
MIN_EXTREMES = 10     # businesses needed to show lowest/highest price lists
N_TIERS = 5           # price levels shown on each side
QUALITY_SUMMARY = Path("data/profile/hospital_quality.json")

COMPARISON = """
SELECT network, code, label, category, compared_with, hospitals, hospital_median, others, other_median, ratio
FROM agg_hospital_vs_alternative ORDER BY network, ratio DESC
"""

QUALITY_GROUPS = """
SELECT median(price_index) FILTER (WHERE rating >= 4) AS top_rated_index,
       median(price_index) FILTER (WHERE rating <= 2) AS low_rated_index,
       count(*) FILTER (WHERE rating >= 4) AS top_rated,
       count(*) FILTER (WHERE rating >= 4 AND price_index < 1) AS top_rated_below_typical,
       count(*) FILTER (WHERE rating <= 2) AS low_rated,
       count(*) FILTER (WHERE rating <= 2 AND price_index >= 1) AS low_rated_above_typical
FROM hospital_value WHERE single_rated_hospital
"""

# Only settings that normally perform each kind of service (keeps fee-schedule "phantom" rates out).
RELEVANT = """(p.compare_class = 'professional'
  OR (p.category IN ('imaging', 'maternity', 'inpatient') AND b.facility_type = 'Hospital')
  OR (p.category = 'lab' AND b.facility_type IN ('Hospital', 'Lab'))
  OR (p.category = 'surgery' AND b.facility_type IN ('Hospital', 'Surgery center')))"""

BASE = f"""
SELECT f.network, p.billing_code AS code, b.metro, b.business_name, b.facility_type, f.rate
FROM fact_business_price f
JOIN dim_business b USING (tin_value)
JOIN dim_procedure p USING (billing_code_type, billing_code)
WHERE b.state = 'TX' AND f.billing_class = p.compare_class AND f.setting = {SETTING} AND {RELEVANT}
"""

STATS = """count(*) AS businesses,
  quantile_cont(rate, 0.10) AS p10, quantile_cont(rate, 0.25) AS p25, median(rate) AS p50,
  quantile_cont(rate, 0.75) AS p75, quantile_cont(rate, 0.90) AS p90,
  quantile_cont(rate, 0.90) / nullif(quantile_cont(rate, 0.10), 0) AS spread"""

STATEWIDE = f"""
SELECT network, code, {STATS} FROM ({BASE})
GROUP BY ALL HAVING count(*) >= {MIN_RANGE}
"""

METROS = f"""
SELECT network, coalesce(metro, 'All Texas') AS metro, {STATS}
FROM ({BASE}) WHERE code = ?
GROUP BY GROUPING SETS ((network, metro), (network))
HAVING count(*) >= {MIN_RANGE} AND (metro IS NULL OR list_contains(?, metro))
ORDER BY network, businesses DESC
"""

EXTREMES = f"""
WITH src AS (SELECT * FROM ({BASE}) WHERE code = ?),
scoped AS (
  SELECT * FROM src WHERE list_contains(?, metro)
  UNION ALL
  SELECT * REPLACE ('All Texas' AS metro) FROM src
),
sized AS (SELECT *, count(*) OVER (PARTITION BY network, metro) AS group_n FROM scoped),
tiers AS (
  SELECT network, metro, round(rate) AS rate, count(*) AS businesses,
         list(business_name ORDER BY business_name)[1:2] AS examples
  FROM sized WHERE group_n >= {MIN_EXTREMES}
  GROUP BY ALL
),
ranked AS (
  SELECT *, row_number() OVER (PARTITION BY network, metro ORDER BY rate) AS lo,
            row_number() OVER (PARTITION BY network, metro ORDER BY rate DESC) AS hi
  FROM tiers
)
SELECT network, metro, 'lowest' AS side, rate, businesses, examples FROM ranked WHERE lo <= {N_TIERS}
UNION ALL
SELECT network, metro, 'highest' AS side, rate, businesses, examples FROM ranked WHERE hi <= {N_TIERS}
ORDER BY network, metro, side, rate
"""


def rows(con: duckdb.DuckDBPyConnection, sql: str, params: list | None = None) -> list[dict]:
    cur = con.execute(sql, params or [])
    cols = [d[0] for d in cur.description]
    return [{c: round(v, 2) if isinstance(v, float) else v for c, v in zip(cols, r)} for r in cur.fetchall()]


def write(path: Path, obj) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, separators=(",", ":"))
    path.write_text(text)
    return len(text)


def manifest_totals() -> dict:
    files = [json.loads(Path(p).read_text()) for p in glob.glob("data/extracted/*/snapshot=????-??-??/manifest.json")]
    return {
        "files": len(files),
        "procedures_scanned": sum(m["items_seen"] for m in files),
        "rate_rows": sum(m["rate_rows_written"] for m in files),
        "provider_rows": sum(m["provider_rows_written"] for m in files),
        "orphan_provider_groups": sum(m["orphan_provider_groups"] for m in files),
        "snapshots": sorted({m["snapshot"] for m in files}),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=Path("data/warehouse.duckdb"))
    ap.add_argument("--out", type=Path, default=Path("site/data"))
    args = ap.parse_args()
    con = duckdb.connect(str(args.db), read_only=True)

    top_metros = [r[0] for r in con.execute("""
        SELECT metro FROM dim_business WHERE state = 'TX' AND metro <> 'Unknown'
        GROUP BY 1 ORDER BY count(*) DESC LIMIT 7""").fetchall()]
    procedures = rows(con, "SELECT billing_code_type AS code_type, billing_code AS code, category, label, "
                           "compare_class FROM dim_procedure ORDER BY category, label")
    by_code: dict[str, list] = {}
    for r in rows(con, STATEWIDE):
        by_code.setdefault(r.pop("code"), []).append(r)
    for p in procedures:
        p["statewide"] = by_code.get(p["code"], [])

    sizes = {
        "meta.json": write(args.out / "meta.json", {
            "generated": dt.date.today().isoformat(),
            "networks": rows(con, "SELECT * FROM dim_network"),
            "metros": top_metros,
            "pipeline": manifest_totals(),
            "warehouse": json.loads(Path("data/profile/warehouse_checks.json").read_text()),
            "rules": {"min_businesses_for_range": MIN_RANGE, "min_businesses_for_lists": MIN_EXTREMES},
        }),
        "procedures.json": write(args.out / "procedures.json", procedures),
        "findings.json": write(args.out / "findings.json", rows(con, COMPARISON)),
    }
    if QUALITY_SUMMARY.exists():
        quality = json.loads(QUALITY_SUMMARY.read_text())
        quality["groups"] = rows(con, QUALITY_GROUPS)[0]
        sizes["quality.json"] = write(args.out / "quality.json", quality)

    for p in procedures:
        if not p["statewide"]:
            continue
        detail = {"metros": rows(con, METROS, [p["code"], top_metros]),
                  "extremes": rows(con, EXTREMES, [p["code"], top_metros])}
        sizes[f"procedure/{p['code']}.json"] = write(args.out / "procedure" / f"{p['code']}.json", detail)

    with_data = sum(1 for p in procedures if p["statewide"])
    print(json.dumps({"procedures": len(procedures), "procedures_with_data": with_data,
                      "files": len(sizes), "quality_exported": "quality.json" in sizes,
                      "total_kb": round(sum(sizes.values()) / 1024),
                      "largest_kb": round(max(sizes.values()) / 1024), "top_metros": top_metros}, indent=2))


if __name__ == "__main__":
    main()