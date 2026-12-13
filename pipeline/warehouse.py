#!/usr/bin/env python3
"""Build the analysis warehouse (DuckDB) from extracted Parquet and reference tables.

Comparison rules:
  * only 'negotiated' dollar rates above zero with no billing-code modifier are compared
    (percentage and per-diem contracts are counted in contract_mix, never mixed into prices;
    modifiers such as 26/TC price part of a service, not the whole service)
  * one price per business (tax ID) per network, procedure, billing class and setting: its median rate
  * a business is placed in the metro where most of its NPIs practise
  * facility type and display name come from the business's organisation NPIs in the national registry.
    'Hospital' means a general acute care hospital; rehab, long-term care and psychiatric hospitals are
    'Specialty hospital' because they do not normally provide outpatient scans, labs or surgery
  * agg_hospital_vs_alternative compares hospitals with the setting that usually does the work outside a
    hospital: imaging centers (all-in professional price), independent labs and surgery centers

Usage: python -m pipeline.warehouse
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb

RATES = "data/extracted/network=*/snapshot=????-??-??/rates.parquet"  # excludes in-progress .tmp folders
PROVIDERS = "data/extracted/network=*/snapshot=????-??-??/providers.parquet"
ADD_ON_CODES = ("29826",)  # billed alongside another procedure, so its price is partial on its own
MIN_COMPARE = 10           # businesses needed on each side of a hospital vs alternative comparison


def sql_list(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


SQL = """
CREATE OR REPLACE TABLE dim_procedure AS
SELECT code_type AS billing_code_type, code AS billing_code, category, label,
       CASE WHEN category IN ('visit', 'therapy') THEN 'professional' ELSE 'institutional' END AS compare_class
FROM read_csv('{codes}', header = true, all_varchar = true);

CREATE OR REPLACE TABLE dim_network AS
SELECT * FROM read_csv('{networks}', header = true, all_varchar = true);

CREATE OR REPLACE VIEW rates AS
SELECT * FROM read_parquet('{rates}', hive_partitioning = true);

CREATE OR REPLACE VIEW group_providers AS
SELECT * FROM read_parquet('{providers}', hive_partitioning = true);

CREATE OR REPLACE TABLE dim_business AS
WITH tin_npi AS (SELECT DISTINCT tin_value, npi FROM group_providers),
loc AS (
  SELECT t.tin_value, n.state,
         CASE WHEN n.npi IS NULL OR z.zip5 IS NULL THEN 'Unknown'
              ELSE coalesce(z.cbsa_title, 'Non-metro') END AS metro,
         count(*) AS k
  FROM tin_npi t
  LEFT JOIN '{nppes}' n USING (npi)
  LEFT JOIN '{zip_metro}' z ON z.zip5 = n.zip5
  GROUP BY ALL
),
best AS (SELECT * FROM loc QUALIFY row_number() OVER (PARTITION BY tin_value ORDER BY k DESC, metro) = 1),
names AS (SELECT tin_value, mode(business_name) AS file_name FROM group_providers GROUP BY 1),
sizes AS (SELECT tin_value, count(*) AS npis FROM tin_npi GROUP BY 1),
orgs AS (
  SELECT t.tin_value, n.name,
         CASE WHEN n.taxonomy LIKE '282N%' THEN 1                  -- general acute care hospital
              WHEN regexp_matches(n.taxonomy, '^28[2-6]') THEN 2   -- rehab, long-term care, psychiatric, other
              WHEN n.taxonomy = '261QA1903X' THEN 3                -- ambulatory surgery center
              WHEN n.taxonomy LIKE '261QR02%' THEN 4               -- imaging center
              WHEN n.taxonomy LIKE '291U%' THEN 5                  -- clinical lab
              WHEN n.taxonomy = '261QE0700X' THEN 6                -- freestanding ER
              ELSE 7 END AS rnk
  FROM tin_npi t JOIN '{nppes}' n USING (npi)
  WHERE n.entity_type = 2
),
ftype AS (  -- best facility rank per business, and the registry name of an organisation at that rank
  SELECT tin_value, min(rnk) AS rnk, arg_min(name, rnk) AS org_name FROM orgs GROUP BY 1
)
SELECT names.tin_value,
       coalesce(ftype.org_name, names.file_name) AS business_name,
       names.file_name, best.metro, best.state, sizes.npis,
       CASE coalesce(ftype.rnk, 7) WHEN 1 THEN 'Hospital' WHEN 2 THEN 'Specialty hospital'
            WHEN 3 THEN 'Surgery center' WHEN 4 THEN 'Imaging center' WHEN 5 THEN 'Lab'
            WHEN 6 THEN 'Freestanding ER' ELSE 'Physician practice or other' END AS facility_type
FROM names JOIN sizes USING (tin_value) LEFT JOIN best USING (tin_value) LEFT JOIN ftype USING (tin_value);

CREATE OR REPLACE TABLE contract_mix AS
SELECT network, billing_code_type, billing_code, billing_class, negotiated_type,
       (billing_code_modifier IS NOT NULL) AS has_modifier, count(*) AS rate_rows
FROM rates GROUP BY ALL;

CREATE OR REPLACE TABLE fact_business_price AS
SELECT r.network, r.snapshot, r.billing_code_type, r.billing_code, r.billing_class, r.setting,
       g.tin_value, median(r.negotiated_rate) AS rate, count(*) AS rate_rows
FROM rates r
JOIN (SELECT DISTINCT network, provider_group_id, tin_value FROM group_providers) g
  USING (network, provider_group_id)
WHERE r.negotiated_type = 'negotiated' AND r.negotiated_rate > 0 AND r.billing_code_modifier IS NULL
GROUP BY ALL;

CREATE OR REPLACE TABLE agg_procedure_metro AS
SELECT f.network, f.billing_code_type, f.billing_code, f.billing_class, f.setting,
       coalesce(b.metro, 'All Texas') AS metro,
       count(*) AS businesses,
       quantile_cont(f.rate, 0.10) AS p10, quantile_cont(f.rate, 0.25) AS p25,
       median(f.rate) AS p50,
       quantile_cont(f.rate, 0.75) AS p75, quantile_cont(f.rate, 0.90) AS p90,
       quantile_cont(f.rate, 0.90) / nullif(quantile_cont(f.rate, 0.10), 0) AS spread
FROM fact_business_price f JOIN dim_business b USING (tin_value)
WHERE b.state = 'TX'
GROUP BY GROUPING SETS ((f.network, f.billing_code_type, f.billing_code, f.billing_class, f.setting, b.metro),
                        (f.network, f.billing_code_type, f.billing_code, f.billing_class, f.setting));

CREATE OR REPLACE TABLE agg_procedure_facility AS
SELECT f.network, f.billing_code_type, f.billing_code, f.billing_class, f.setting, b.facility_type,
       count(*) AS businesses, median(f.rate) AS p50
FROM fact_business_price f JOIN dim_business b USING (tin_value)
WHERE b.state = 'TX'
GROUP BY ALL;

CREATE OR REPLACE TABLE agg_hospital_vs_alternative AS
WITH rule(category, alt, alt_class) AS (VALUES ('imaging', 'Imaging center', 'professional'),
                                               ('lab', 'Lab', 'institutional'),
                                               ('surgery', 'Surgery center', 'institutional'))
SELECT h.network, p.billing_code_type, p.billing_code AS code, p.label, p.category, rule.alt AS compared_with,
       h.businesses AS hospitals, h.p50 AS hospital_median,
       o.businesses AS others, o.p50 AS other_median, h.p50 / o.p50 AS ratio
FROM dim_procedure p JOIN rule USING (category)
JOIN agg_procedure_facility h ON h.billing_code_type = p.billing_code_type AND h.billing_code = p.billing_code
 AND h.facility_type = 'Hospital' AND h.billing_class = 'institutional' AND h.setting = 'outpatient'
JOIN agg_procedure_facility o ON o.network = h.network AND o.billing_code_type = h.billing_code_type
 AND o.billing_code = h.billing_code AND o.setting = h.setting
 AND o.facility_type = rule.alt AND o.billing_class = rule.alt_class
WHERE h.businesses >= {min_compare} AND o.businesses >= {min_compare} AND p.billing_code NOT IN {add_on};
"""

CHECKS = {
    "networks_loaded": "SELECT count(DISTINCT network) FROM rates",
    "rate_rows": "SELECT count(*) FROM rates",
    "rate_rows_compared": "SELECT count(*) FROM rates WHERE negotiated_type = 'negotiated' "
                          "AND negotiated_rate > 0 AND billing_code_modifier IS NULL",
    "businesses": "SELECT count(*) FROM dim_business",
    "businesses_in_texas": "SELECT count(*) FROM dim_business WHERE state = 'TX'",
    "businesses_unknown_location": "SELECT count(*) FROM dim_business WHERE metro = 'Unknown' OR metro IS NULL",
    "businesses_renamed_from_registry": "SELECT count(*) FROM dim_business WHERE business_name <> file_name",
    "businesses_by_type": "SELECT string_agg(facility_type || '=' || n, ', ') FROM "
                          "(SELECT facility_type, count(*) AS n FROM dim_business GROUP BY 1 ORDER BY 2 DESC)",
    "fact_rows": "SELECT count(*) FROM fact_business_price",
    "comparisons": "SELECT count(*) FROM agg_hospital_vs_alternative",
    "duplicate_fact_keys": """SELECT count(*) FROM (SELECT network, billing_code_type, billing_code, billing_class,
                              setting, tin_value FROM fact_business_price GROUP BY ALL HAVING count(*) > 1)""",
}

HEADLINE = """
SELECT label, compared_with, hospitals, round(hospital_median) AS hospital_median,
       others, round(other_median) AS other_median, round(ratio, 1) AS times_more
FROM agg_hospital_vs_alternative
WHERE network = 'blue_choice_ppo'
ORDER BY ratio DESC LIMIT 12
"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=Path("data/warehouse.duckdb"))
    ap.add_argument("--memory", default="8GB")
    ap.add_argument("--threads", type=int, default=4)
    args = ap.parse_args()

    con = duckdb.connect(str(args.db))
    con.execute(f"SET memory_limit = '{args.memory}'; SET threads = {args.threads}")
    con.execute(SQL.format(
        codes="config/shoppable_codes.csv", networks="config/networks.csv",
        rates=RATES, providers=PROVIDERS,
        nppes="data/reference/nppes_providers.parquet", zip_metro="data/reference/zip_metro.parquet",
        min_compare=MIN_COMPARE, add_on=sql_list(ADD_ON_CODES),
    ))
    checks = {name: con.execute(q).fetchone()[0] for name, q in CHECKS.items()}
    if checks["duplicate_fact_keys"]:
        raise RuntimeError(f"fact_business_price has {checks['duplicate_fact_keys']} duplicate keys")
    Path("data/profile").mkdir(parents=True, exist_ok=True)
    Path("data/profile/warehouse_checks.json").write_text(json.dumps(checks, indent=2))
    print(json.dumps(checks, indent=2))
    print("Hospital vs the setting that usually does the work (Blue Choice PPO):")
    print(con.sql(HEADLINE))


if __name__ == "__main__":
    main()