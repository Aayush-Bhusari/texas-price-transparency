#!/usr/bin/env python3
"""Join hospital prices with Medicare quality star ratings and test whether higher-priced hospitals are rated better.

Links: business (tax ID) -> NPIs -> Medicare CCN (Hospital Enrollments + Additional NPIs) -> overall star rating
(Hospital General Information).

Price index: for each network and procedure, a business's price divided by the median Texas hospital price,
combined across all its procedures with a geometric mean (1.0 = typical, 2.0 = twice typical). Procedures need at
least MIN_HOSPITALS hospitals and a business needs at least MIN_OBSERVATIONS prices.

Unit of analysis is the hospital (CCN), not the tax ID:
  * only tax IDs that map to exactly one hospital are used, so system-wide tax IDs do not blur ratings
  * a hospital that contracts under several tax IDs is represented by its main contract (most prices)
  * that main contract must also be the hospital's largest contract overall; when a system-wide contract is
    larger, the hospital's real prices sit in the system contract, so the hospital is left out
  * location comes from the hospital's own ZIP code in the Medicare file
A robustness check uses every rated tax ID, including system-wide ones, with their average rating.

Usage: python -m pipeline.hospital_quality
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import duckdb

MIN_HOSPITALS = 20
MIN_OBSERVATIONS = 10
VALUE_MIN_RATING = 4
VALUE_MAX_INDEX = 0.9
MIN_METRO_HOSPITALS = 10

SQL = """
CREATE OR REPLACE TABLE dim_hospital_quality AS
SELECT lpad(trim("Facility ID"), 6, '0') AS ccn, "Facility Name" AS hospital_name, "City/Town" AS city,
       "State" AS state, lpad(left(trim("ZIP Code"), 5), 5, '0') AS zip5,
       "Hospital Type" AS hospital_type, "Hospital Ownership" AS ownership,
       TRY_CAST("Hospital overall rating" AS INTEGER) AS rating
FROM read_csv('{general}', header = true, all_varchar = true);

CREATE OR REPLACE TABLE bridge_npi_ccn AS
WITH enr AS (
  SELECT "ENROLLMENT ID" AS enrollment_id, TRY_CAST("NPI" AS BIGINT) AS npi, lpad(trim("CCN"), 6, '0') AS ccn
  FROM read_csv('{enrollments}', header = true, all_varchar = true)
  WHERE "CCN" IS NOT NULL
),
extra AS (
  SELECT "ENROLLMENT ID" AS enrollment_id, TRY_CAST("NPI" AS BIGINT) AS npi
  FROM read_csv('{additional}', header = true, all_varchar = true)
)
SELECT npi, ccn FROM enr WHERE npi IS NOT NULL
UNION
SELECT extra.npi, enr.ccn FROM extra JOIN enr USING (enrollment_id) WHERE extra.npi IS NOT NULL;

CREATE OR REPLACE TABLE bridge_tin_ccn AS
SELECT DISTINCT g.tin_value, m.ccn
FROM (SELECT DISTINCT tin_value, npi FROM group_providers) g
JOIN bridge_npi_ccn m USING (npi);

CREATE OR REPLACE TABLE business_quality AS
SELECT x.tin_value, count(*) AS ccns, count(q.rating) AS rated_ccns, avg(q.rating) AS rating
FROM bridge_tin_ccn x LEFT JOIN dim_hospital_quality q USING (ccn)
GROUP BY 1;

CREATE OR REPLACE TABLE hospital_price_index AS
WITH obs AS (
  SELECT f.network, f.billing_code, f.tin_value, f.rate
  FROM fact_business_price f
  JOIN dim_business b USING (tin_value)
  JOIN dim_procedure p USING (billing_code_type, billing_code)
  WHERE b.state = 'TX' AND b.facility_type = 'Hospital' AND f.billing_class = 'institutional'
    AND p.category IN ('imaging', 'lab', 'surgery', 'maternity', 'inpatient')
    AND f.setting = CASE WHEN p.billing_code_type = 'MS-DRG' THEN 'inpatient' ELSE 'outpatient' END
    AND p.billing_code <> '29826'
),
med AS (
  SELECT network, billing_code, median(rate) AS med
  FROM obs GROUP BY ALL HAVING count(*) >= {min_hospitals}
)
SELECT o.tin_value, count(*) AS observations, count(DISTINCT o.billing_code) AS procedures,
       exp(avg(ln(o.rate / m.med))) AS price_index
FROM obs o JOIN med m USING (network, billing_code)
GROUP BY 1 HAVING count(*) >= {min_observations};

CREATE OR REPLACE TABLE hospital_value AS
WITH one_hospital_tins AS (
  SELECT tin_value, any_value(ccn) AS ccn FROM bridge_tin_ccn GROUP BY 1 HAVING count(*) = 1
),
largest_contract AS (  -- biggest contract touching each hospital, including system-wide tax IDs
  SELECT x.ccn, max(h.observations) AS max_observations
  FROM bridge_tin_ccn x JOIN hospital_price_index h USING (tin_value)
  GROUP BY 1
),
main_contract AS (
  SELECT t.ccn, h.tin_value, h.price_index, h.observations, h.procedures,
         count(*) OVER (PARTITION BY t.ccn) AS tins_for_hospital
  FROM hospital_price_index h JOIN one_hospital_tins t USING (tin_value)
  QUALIFY row_number() OVER (PARTITION BY t.ccn ORDER BY h.observations DESC, h.tin_value) = 1
)
SELECT c.ccn, c.tin_value, q.hospital_name,
       CASE WHEN z.zip5 IS NULL THEN 'Unknown' ELSE coalesce(z.cbsa_title, 'Non-metro') END AS metro,
       c.price_index, c.observations, c.procedures, c.tins_for_hospital, q.rating,
       (c.observations >= l.max_observations) AS is_largest_contract,
       (q.rating IS NOT NULL AND c.observations >= l.max_observations) AS single_rated_hospital
FROM main_contract c
JOIN largest_contract l USING (ccn)
JOIN dim_hospital_quality q USING (ccn)
LEFT JOIN '{zip_metro}' z ON z.zip5 = q.zip5
WHERE q.state = 'TX';
"""


def ranks(values: list[float]) -> list[float]:
    """Rank values from 1, giving tied values their average rank."""
    order = sorted(range(len(values)), key=values.__getitem__)
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def pearson(x: list[float], y: list[float]) -> float:
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    return sxy / math.sqrt(sxx * syy)


def spearman(x: list[float], y: list[float]) -> dict:
    """Spearman correlation with an approximate 95% confidence interval (Fisher z, Fieller standard error)."""
    n = len(x)
    rho = pearson(ranks(x), ranks(y))
    z, se = math.atanh(max(min(rho, 0.999999), -0.999999)), 1.06 / math.sqrt(n - 3)
    return {"n": n, "rho": round(rho, 3),
            "ci95": [round(math.tanh(z - 1.96 * se), 3), round(math.tanh(z + 1.96 * se), 3)]}


def rows(con: duckdb.DuckDBPyConnection, sql: str) -> list[dict]:
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    return [{c: round(v, 2) if isinstance(v, float) else v for c, v in zip(cols, r)} for r in cur.fetchall()]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=Path("data/warehouse.duckdb"))
    ap.add_argument("--out", type=Path, default=Path("data/profile/hospital_quality.json"))
    args = ap.parse_args()

    con = duckdb.connect(str(args.db))
    con.execute(SQL.format(
        general="data/raw/hospital_general_info.csv", enrollments="data/raw/hospital_enrollments.csv",
        additional="data/raw/hospital_additional_npis.csv", zip_metro="data/reference/zip_metro.parquet",
        min_hospitals=MIN_HOSPITALS, min_observations=MIN_OBSERVATIONS,
    ))

    coverage = rows(con, """
        SELECT (SELECT count(*) FROM hospital_price_index) AS hospitals_with_price_index,
               (SELECT count(*) FROM hospital_value) AS matched_to_one_medicare_hospital,
               (SELECT count(*) FROM hospital_value WHERE tins_for_hospital > 1) AS hospitals_with_several_contracts,
               (SELECT count(*) FROM hospital_value WHERE NOT is_largest_contract)
                   AS excluded_main_contract_is_system_wide,
               (SELECT count(*) FROM hospital_value WHERE single_rated_hospital) AS single_rated_hospital,
               (SELECT count(*) FROM hospital_value WHERE metro = 'Unknown') AS unknown_location""")[0]

    by_stars = rows(con, """
        SELECT CAST(rating AS INTEGER) AS stars, count(*) AS hospitals,
               quantile_cont(price_index, 0.25) AS p25, median(price_index) AS median_index,
               quantile_cont(price_index, 0.75) AS p75
        FROM hospital_value WHERE single_rated_hospital GROUP BY 1 ORDER BY 1""")

    single = con.execute("SELECT rating, price_index FROM hospital_value WHERE single_rated_hospital").fetchall()
    every = con.execute("""SELECT q.rating, h.price_index FROM hospital_price_index h
                           JOIN business_quality q USING (tin_value) WHERE q.rated_ccns > 0""").fetchall()
    metro = con.execute(f"""
        SELECT rating, price_index / median(price_index) OVER (PARTITION BY metro) AS relative
        FROM hospital_value WHERE single_rated_hospital AND metro <> 'Unknown'
        QUALIFY count(*) OVER (PARTITION BY metro) >= {MIN_METRO_HOSPITALS}""").fetchall()

    quadrants = rows(con, f"""
        SELECT CASE WHEN rating >= {VALUE_MIN_RATING} THEN '4-5 stars' WHEN rating <= 2 THEN '1-2 stars'
                    ELSE '3 stars' END AS quality,
               CASE WHEN price_index < 1 THEN 'below typical price' ELSE 'at or above typical price' END AS price,
               count(*) AS hospitals
        FROM hospital_value WHERE single_rated_hospital GROUP BY ALL ORDER BY 1, 2""")

    value_list = rows(con, f"""
        SELECT metro, hospital_name, CAST(rating AS INTEGER) AS stars, price_index, observations
        FROM hospital_value
        WHERE single_rated_hospital AND rating >= {VALUE_MIN_RATING} AND price_index <= {VALUE_MAX_INDEX}
          AND metro <> 'Unknown'
        QUALIFY row_number() OVER (PARTITION BY metro ORDER BY price_index) <= 5
        ORDER BY metro, price_index""")

    summary = {
        "coverage": coverage,
        "by_stars": by_stars,
        "correlation_single_hospital": spearman([r for r, _ in single], [p for _, p in single]),
        "correlation_all_rated_avg": spearman([r for r, _ in every], [p for _, p in every]),
        "correlation_within_metro": spearman([r for r, _ in metro], [p for _, p in metro]),
        "quadrants": quadrants,
        "value_list": value_list,
        "rules": {"min_hospitals_per_procedure": MIN_HOSPITALS, "min_observations": MIN_OBSERVATIONS,
                  "value_min_rating": VALUE_MIN_RATING, "value_max_index": VALUE_MAX_INDEX},
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2))

    print(json.dumps({k: summary[k] for k in ("coverage", "correlation_single_hospital",
                                              "correlation_all_rated_avg", "correlation_within_metro")}, indent=2))
    print(con.sql("""SELECT CAST(rating AS INTEGER) AS stars, count(*) AS hospitals,
                            round(median(price_index), 2) AS typical_price_index
                     FROM hospital_value WHERE single_rated_hospital GROUP BY 1 ORDER BY 1"""))
    print(json.dumps(quadrants, indent=2))
    print(con.sql(f"""SELECT metro, hospital_name, CAST(rating AS INTEGER) AS stars, round(price_index, 2) AS idx,
                             observations, tins_for_hospital
                      FROM hospital_value
                      WHERE single_rated_hospital AND rating >= {VALUE_MIN_RATING} AND price_index <= {VALUE_MAX_INDEX}
                        AND metro <> 'Unknown'
                      ORDER BY metro, price_index"""))


if __name__ == "__main__":
    main()