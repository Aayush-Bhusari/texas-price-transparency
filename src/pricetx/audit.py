"""Data-quality audit of every network x procedure price range shown on the site.

Uses the site's own comparison rules (pricetx.export.BASE) and flags patterns that make a range misleading:
  * tie:        30%+ of businesses share one identical price (a fee schedule)
  * thin:       fewer than 20 businesses
  * spread:     90th percentile above 10x the 10th
  * flat floor: the five lowest prices are all identical
Writes every combination to data/profile/quality_report.csv and returns totals.
"""

from __future__ import annotations

import csv
from typing import Any

import duckdb

from pricetx.export import BASE
from pricetx.settings import Paths
from pricetx.sqlutil import rows

TIE_SHARE = 30
THIN_BELOW = 20
SPREAD_ABOVE = 10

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
       (100.0 * m.mode_n / s.n >= {TIE_SHARE}) AS flag_tie,
       (s.n < {THIN_BELOW}) AS flag_thin,
       (s.p90 / nullif(s.p10, 0) > {SPREAD_ABOVE}) AS flag_spread,
       (l.low5_distinct = 1) AS flag_flat_floor
FROM stats s
JOIN modes m USING (network, code)
JOIN lows l USING (network, code)
JOIN dim_procedure p ON p.billing_code = s.code
ORDER BY s.network, p.category, p.label
"""


def audit(paths: Paths) -> dict[str, Any]:
    """Write the full report to CSV and return flag totals overall and by category."""
    con = duckdb.connect(str(paths.warehouse), read_only=True)
    rel = con.sql(REPORT)
    out = paths.profile / "quality_report.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(rel.columns)
        writer.writerows(rel.fetchall())

    flags = """sum(flag_tie::INT) AS ties, sum(flag_thin::INT) AS thin,
               sum(coalesce(flag_spread, false)::INT) AS extreme_spread, sum(flag_flat_floor::INT) AS flat_floor"""
    totals = rows(
        con,
        f"""WITH r AS ({REPORT})
            SELECT count(*) AS combinations, {flags},
                   sum((flag_tie OR flag_thin OR coalesce(flag_spread, false) OR flag_flat_floor)::INT) AS any_flag
            FROM r""",
    )[0]
    by_category = rows(
        con,
        f"WITH r AS ({REPORT}) SELECT category, count(*) AS combinations, {flags} FROM r GROUP BY 1 ORDER BY 2 DESC",
    )
    con.close()
    return {"report": str(out), "totals": totals, "by_category": by_category}
