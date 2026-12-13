"""Do higher-priced hospitals have better Medicare star ratings? (tables in sql/quality.sql)

Reports price index by star rating, three Spearman correlations (one-hospital matches, every rated tax ID,
and within metro), quadrant counts and a list of highly rated hospitals paid below the typical price.

Runs single-threaded: the price index averages floating-point logarithms, and a parallel sum adds them in a
different order on each run, which can break exact ties between hospitals with identical contracts.
"""

from __future__ import annotations

import json
from typing import Any

import duckdb

from pricetx.settings import Paths
from pricetx.sqlutil import load_sql, rows
from pricetx.stats import spearman

MIN_HOSPITALS = 20  # hospitals a procedure needs to have a Texas median
MIN_OBSERVATIONS = 10  # prices a hospital needs to get a price index
VALUE_MIN_RATING = 4
VALUE_MAX_INDEX = 0.9
MIN_METRO_HOSPITALS = 10


def analyze(paths: Paths) -> dict[str, Any]:
    """Build the quality tables, compute the summary, save it to data/profile and return it."""
    con = duckdb.connect(str(paths.warehouse))
    con.execute("SET threads = 1")  # fixed summation order, so repeated runs are identical
    con.execute(
        load_sql(
            "quality.sql",
            general=paths.raw / "hospital_general_info.csv",
            enrollments=paths.raw / "hospital_enrollments.csv",
            additional=paths.raw / "hospital_additional_npis.csv",
            zip_metro=paths.reference / "zip_metro.parquet",
            min_hospitals=MIN_HOSPITALS,
            min_observations=MIN_OBSERVATIONS,
        )
    )

    coverage = rows(
        con,
        """
        SELECT (SELECT count(*) FROM hospital_price_index) AS hospitals_with_price_index,
               (SELECT count(*) FROM hospital_value) AS matched_to_one_medicare_hospital,
               (SELECT count(*) FROM hospital_value WHERE tins_for_hospital > 1) AS hospitals_with_several_contracts,
               (SELECT count(*) FROM hospital_value WHERE NOT is_largest_contract)
                   AS excluded_main_contract_is_system_wide,
               (SELECT count(*) FROM hospital_value WHERE single_rated_hospital) AS single_rated_hospital,
               (SELECT count(*) FROM hospital_value WHERE metro = 'Unknown') AS unknown_location""",
    )[0]

    by_stars = rows(
        con,
        """
        SELECT CAST(rating AS INTEGER) AS stars, count(*) AS hospitals,
               quantile_cont(price_index, 0.25) AS p25, median(price_index) AS median_index,
               quantile_cont(price_index, 0.75) AS p75
        FROM hospital_value WHERE single_rated_hospital GROUP BY 1 ORDER BY 1""",
    )

    single = con.execute(
        "SELECT rating, price_index FROM hospital_value WHERE single_rated_hospital ORDER BY ccn"
    ).fetchall()
    every = con.execute(
        """SELECT q.rating, h.price_index FROM hospital_price_index h
           JOIN business_quality q USING (tin_value) WHERE q.rated_ccns > 0 ORDER BY h.tin_value"""
    ).fetchall()
    metro = con.execute(
        f"""SELECT rating, round(price_index / median(price_index) OVER (PARTITION BY metro), 6) AS relative
            FROM hospital_value WHERE single_rated_hospital AND metro <> 'Unknown'
            QUALIFY count(*) OVER (PARTITION BY metro) >= {MIN_METRO_HOSPITALS}
            ORDER BY ccn"""
    ).fetchall()

    quadrants = rows(
        con,
        f"""
        SELECT CASE WHEN rating >= {VALUE_MIN_RATING} THEN '4-5 stars' WHEN rating <= 2 THEN '1-2 stars'
                    ELSE '3 stars' END AS quality,
               CASE WHEN price_index < 1 THEN 'below typical price' ELSE 'at or above typical price' END AS price,
               count(*) AS hospitals
        FROM hospital_value WHERE single_rated_hospital GROUP BY ALL ORDER BY 1, 2""",
    )

    value_list = rows(
        con,
        f"""
        SELECT metro, hospital_name, CAST(rating AS INTEGER) AS stars, price_index, observations
        FROM hospital_value
        WHERE single_rated_hospital AND rating >= {VALUE_MIN_RATING} AND price_index <= {VALUE_MAX_INDEX}
          AND metro <> 'Unknown'
        QUALIFY row_number() OVER (PARTITION BY metro ORDER BY price_index, ccn) <= 5
        ORDER BY metro, price_index, ccn""",
    )
    con.close()

    summary = {
        "coverage": coverage,
        "by_stars": by_stars,
        "correlation_single_hospital": spearman([r for r, _ in single], [p for _, p in single]),
        "correlation_all_rated_avg": spearman([r for r, _ in every], [p for _, p in every]),
        "correlation_within_metro": spearman([r for r, _ in metro], [p for _, p in metro]),
        "quadrants": quadrants,
        "value_list": value_list,
        "rules": {
            "min_hospitals_per_procedure": MIN_HOSPITALS,
            "min_observations": MIN_OBSERVATIONS,
            "value_min_rating": VALUE_MIN_RATING,
            "value_max_index": VALUE_MAX_INDEX,
        },
    }
    paths.profile.mkdir(parents=True, exist_ok=True)
    (paths.profile / "hospital_quality.json").write_text(json.dumps(summary, indent=2))
    return summary
