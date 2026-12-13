#!/usr/bin/env python3
"""Data-quality report across every network and procedure shown on the site.

Flags patterns that make a price range misleading:
  * tie:        30%+ of businesses share one identical price (a fee schedule, often listed but never performed)
  * thin:       fewer than 20 businesses
  * spread:     90th percentile above 10x the 10th
  * flat floor: the five lowest prices are all identical
Also compares hospital sub-types overall vs at each procedure's most common hospital price, to see whether
long-term care, rehab or psychiatric hospitals are distorting the hospital group.

Usage: python -m tools.quality_report   (writes data/profile/quality_report.csv)
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import duckdb

from pipeline.export import BASE

NPPES = "data/reference/nppes_providers.parquet"

REPORT = f"""
WITH base AS ({BASE}),
counts AS (SELECT network, code, round(rate, 2) AS r, count(*) AS k FROM base GROUP BY ALL),
modes AS (SELECT network, code, arg_max(r, k) AS mode_price, max(k) AS mode_n FROM counts GROUP BY ALL),
lows AS (
  SELECT network, code, count(DISTINCT round(rate, 2)) AS low5_distinct
  FROM (SELECT *, row_number() OVER (PARTITION BY network, code ORDER BY rate) AS rn FROM base)
  WHERE rn <= 5 GROUP BY ALL
),
stats AS (
  SELECT network, code, count(*) AS n, count(DISTINCT round(rate, 2)) AS distinct_prices,
         quantile_cont(rate, 0.1) AS p10, median(rate) AS p50, quantile_cont(rate, 0.9) AS p90
  FROM base GROUP BY ALL
)
SELECT s.network, s.code, p.label, p.category, s.n, s.distinct_prices,
       round(100.0 * m.mode_n / s.n, 1) AS pct_at_mode, m.mode_price,
       round(s.p10) AS p10, round(s.p50) AS p50, round(s.p90) AS p90,
       round(s.p90 / nullif(s.p10, 0), 1) AS spread, l.low5_distinct,
       (100.0 * m.mode_n / s.n >= 30) AS flag_tie,
       (s.n < 20) AS flag_thin,
       (s.p90 / nullif(s.p10, 0) > 10) AS flag_spread,
       (l.low5_distinct = 1) AS flag_flat_floor
FROM stats s
JOIN modes m USING (network, code)
JOIN lows l USING (network, code)
JOIN dim_procedure p ON p.billing_code = s.code
ORDER BY s.network, p.category, p.label
"""

HOSPITAL_SUBTYPES = f"""
WITH hosp AS (
  SELECT f.network, f.billing_code, f.tin_value, round(f.rate, 2) AS r
  FROM fact_business_price f
  JOIN dim_business b USING (tin_value)
  JOIN dim_procedure p USING (billing_code_type, billing_code)
  WHERE b.facility_type = 'Hospital' AND b.state = 'TX' AND f.billing_class = 'institutional'
    AND p.category IN ('imaging', 'lab', 'surgery')
),
modes AS (SELECT network, billing_code, mode(r) AS mode_r FROM hosp GROUP BY ALL),
at_mode AS (
  SELECT DISTINCT h.tin_value FROM hosp h
  JOIN modes m ON h.network = m.network AND h.billing_code = m.billing_code AND h.r = m.mode_r
),
sub AS (
  SELECT t.tin_value,
         min(CASE WHEN n.taxonomy LIKE '282N%' THEN 1 WHEN n.taxonomy LIKE '282E%' THEN 2
                  WHEN n.taxonomy LIKE '283X%' THEN 3 WHEN n.taxonomy LIKE '283Q%' THEN 4 ELSE 5 END) AS k
  FROM (SELECT DISTINCT tin_value, npi FROM group_providers) t
  JOIN '{NPPES}' n USING (npi)
  WHERE n.entity_type = 2 AND regexp_matches(n.taxonomy, '^28[2-6]')
  GROUP BY 1
)
SELECT CASE k WHEN 1 THEN 'General acute care' WHEN 2 THEN 'Long-term care' WHEN 3 THEN 'Rehabilitation'
              WHEN 4 THEN 'Psychiatric' ELSE 'Other hospital type' END AS hospital_type,
       count(*) AS all_hospitals,
       count(*) FILTER (WHERE tin_value IN (SELECT tin_value FROM at_mode)) AS at_a_most_common_price
FROM sub WHERE tin_value IN (SELECT DISTINCT tin_value FROM hosp)
GROUP BY 1 ORDER BY 2 DESC
"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=Path("data/warehouse.duckdb"))
    ap.add_argument("--out", type=Path, default=Path("data/profile/quality_report.csv"))
    args = ap.parse_args()

    con = duckdb.connect(str(args.db), read_only=True)
    rel = con.sql(REPORT)
    columns, data = rel.columns, rel.fetchall()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        writer.writerows(data)

    report = f"read_csv('{args.out}')"
    print("Flags across all network x procedure combinations:")
    print(con.sql(f"""
        SELECT count(*) AS combinations, sum(flag_tie::INT) AS ties, sum(flag_thin::INT) AS thin,
               sum(flag_spread::INT) AS extreme_spread, sum(flag_flat_floor::INT) AS flat_floor,
               sum((flag_tie OR flag_thin OR flag_spread OR flag_flat_floor)::INT) AS any_flag
        FROM {report}"""))
    print("Flags by category:")
    print(con.sql(f"""
        SELECT category, count(*) AS combinations, sum(flag_tie::INT) AS ties, sum(flag_thin::INT) AS thin,
               sum(flag_spread::INT) AS extreme_spread, sum(flag_flat_floor::INT) AS flat_floor
        FROM {report} GROUP BY 1 ORDER BY 2 DESC"""))
    print("Worst ties (Blue Choice PPO):")
    print(con.sql(f"""
        SELECT label, n, pct_at_mode, mode_price, p10, p50, p90, spread
        FROM {report} WHERE network = 'blue_choice_ppo' AND flag_tie
        ORDER BY pct_at_mode DESC LIMIT 12"""))
    print("Hospital types overall vs at a most common (tied) hospital price:")
    print(con.sql(HOSPITAL_SUBTYPES))


if __name__ == "__main__":
    main()