"""Build the analysis warehouse (DuckDB) from extracted Parquet and reference tables (see sql/warehouse.sql)."""

from __future__ import annotations

import json
from typing import Any

import duckdb

from pricetx.settings import Paths
from pricetx.sqlutil import load_sql, sql_list

PARTITIONS = "network=*/snapshot=????-??-??"  # excludes in-progress .tmp folders
ADD_ON_CODES = ("29826",)  # billed alongside another procedure, so its price is partial on its own
MIN_COMPARE = 10  # businesses needed on each side of a hospital vs alternative comparison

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


def build(paths: Paths, memory: str = "8GB", threads: int = 4) -> dict[str, Any]:
    """Rebuild every warehouse table, run the checks, save them to data/profile and return them."""
    con = duckdb.connect(str(paths.warehouse))
    con.execute(f"SET memory_limit = '{memory}'; SET threads = {threads}")
    con.execute(
        load_sql(
            "warehouse.sql",
            codes=paths.codes,
            networks=paths.networks,
            rates=paths.extracted / PARTITIONS / "rates.parquet",
            providers=paths.extracted / PARTITIONS / "providers.parquet",
            nppes=paths.reference / "nppes_providers.parquet",
            zip_metro=paths.reference / "zip_metro.parquet",
            min_compare=MIN_COMPARE,
            add_on=sql_list(ADD_ON_CODES),
        )
    )
    checks = {name: con.execute(q).fetchone()[0] for name, q in CHECKS.items()}  # type: ignore[index]
    if checks["duplicate_fact_keys"]:
        raise RuntimeError(f"fact_business_price has {checks['duplicate_fact_keys']} duplicate keys")
    paths.profile.mkdir(parents=True, exist_ok=True)
    (paths.profile / "warehouse_checks.json").write_text(json.dumps(checks, indent=2))
    con.close()
    return checks


def headline(paths: Paths) -> str:
    """Printable table: hospital vs the setting that usually does the work, Blue Choice PPO."""
    with duckdb.connect(str(paths.warehouse), read_only=True) as con:
        return str(con.sql(HEADLINE))
