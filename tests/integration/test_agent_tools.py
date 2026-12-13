"""Agent tools against the real warehouse. Skipped when data/warehouse.duckdb is missing (for example on GitHub)."""

import json

import duckdb
import pytest

from pricetx.agent.tools import ALL_TEXAS, MAX_ROWS, Toolbox
from pricetx.settings import Paths

PATHS = Paths()
pytestmark = pytest.mark.skipif(not PATHS.warehouse.exists(), reason="needs data/warehouse.duckdb (make all)")


@pytest.fixture(scope="module")
def tb():
    with Toolbox(PATHS.warehouse) as toolbox:
        yield toolbox


def test_price_stats_matches_every_range_on_the_website(tb):
    files = sorted((PATHS.site_data / "procedure").glob("*.json"))
    assert files, "site data missing: run make export"
    checked = 0
    for path in files:
        for site in json.loads(path.read_text())["metros"]:
            got = tb.price_stats(path.stem, site["network"], site["metro"])
            assert got["metro"] == site["metro"]
            (row,) = got["prices"]
            expected = {k: v for k, v in site.items() if k not in ("network", "metro")}
            assert {k: row[k] for k in expected} == expected, (path.stem, site["network"], site["metro"])
            checked += 1
    print(f"\n{checked} website price ranges matched")


def test_ct_scan_matches_the_recorded_finding(tb):
    got = tb.price_stats("74177", "blue_choice_ppo")
    assert got["metro"] == ALL_TEXAS
    assert got["prices"][0]["p50"] == 1764.15
    (comparison,) = got["statewide_hospital_vs_alternative"]
    assert (comparison["hospital_median"], comparison["other_median"]) == (1764.15, 260.76)
    assert "2026-11-16" in got["source"]


def test_short_metro_name_resolves(tb):
    assert tb.price_stats("74177", "blue_choice_ppo", "Dallas")["metro"].startswith("Dallas")


def test_find_procedure_by_code_and_by_label(tb):
    assert len(tb.procedures) == 74
    for p in tb.procedures:
        assert tb.find_procedure(p["code"])["matches"][0]["code"] == p["code"]
        assert p["code"] in [m["code"] for m in tb.find_procedure(p["label"])["matches"]]


def test_find_procedure_falls_back_to_the_full_list(tb):
    result = tb.find_procedure("zzzz")
    assert result["matches"] == []
    assert len(result["all_procedures"]) == 74


@pytest.mark.parametrize(
    ("name", "arguments", "message"),
    [
        ("price_stats", {"code": "99999"}, "unknown procedure code"),
        ("price_stats", {"code": "74177", "network": "aetna"}, "unknown network"),
        ("price_stats", {"cod": "74177"}, "bad arguments"),
        ("make_coffee", {}, "unknown tool"),
        ("run_sql", {"sql": "DROP TABLE dim_network"}, "only a single SELECT"),
        ("run_sql", {"sql": "SELECT 1; DROP TABLE dim_network"}, "one statement"),
        ("run_sql", {"sql": "WITH x AS (SELECT 1) INSERT INTO dim_network VALUES (1, 2, 3)"}, "read-only"),
        ("run_sql", {"sql": "SELECT * FROM read_csv('/etc/passwd')"}, "disabled"),
    ],
)
def test_mistakes_and_unsafe_requests_come_back_as_errors(tb, name, arguments, message):
    assert message in tb.call(name, arguments)["error"]


def test_run_sql_answers_and_caps_rows(tb):
    assert tb.run_sql("SELECT count(*) AS n FROM dim_network")["rows"] == [[6]]
    big = tb.run_sql("SELECT business_name FROM dim_business")
    assert len(big["rows"]) == MAX_ROWS
    assert big["truncated"]


def test_safety_settings_cannot_be_turned_back_on(tb):
    with pytest.raises(duckdb.Error):
        tb.con.execute("SET enable_external_access = true")


def test_specs_describe_every_table_with_columns(tb):
    specs = tb.specs()
    assert [s["function"]["name"] for s in specs] == ["find_procedure", "price_stats", "run_sql"]
    assert "()" not in specs[2]["function"]["description"]


def test_empty_sql_result_explains_the_exact_values(tb):
    result = tb.run_sql("SELECT count(*) FROM dim_business WHERE metro = 'Houston' AND facility_type = 'Hospital'")
    assert result["rows"] == [[0]]
    assert "Houston-Pasadena-The Woodlands, TX" in result["note"]
    assert "Surgery center" in result["note"]


def test_sql_tool_description_lists_the_real_facility_types(tb):
    description = tb.specs()[2]["function"]["description"]
    assert all(t in description for t in tb.facility_types)
    assert "Imaging center" in tb.facility_types
