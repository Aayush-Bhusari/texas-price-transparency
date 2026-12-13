"""End-to-end test: extract, warehouse, quality, export and audit on a small synthetic Texas market.

22 general acute care hospitals and 12 imaging centers price one CT scan. That clears every minimum-count
threshold for the price comparison, so the pipeline runs exactly as on the real data, in about a second.
Each hospital has a single price, below the 10 needed for a price index, so the quality step must handle
"not enough data" gracefully.
"""

import gzip
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from pricetx import audit, export, extract, quality, warehouse
from pricetx.settings import Paths

HOSPITALS = range(1, 23)  # provider groups 1-22
IMAGING = range(23, 35)  # provider groups 23-34
ZIP, METRO = "75001", "Dallas-Fort Worth-Arlington, TX"


def npi(gid: int) -> int:
    return 1_000_000_000 + gid


def hospital_rate(gid: int) -> float:
    return 1000.0 + 50 * gid  # 1050..2100, median 1575


def imaging_rate(gid: int) -> float:
    return 200.0 + 5 * (gid - 22)  # 205..260, median 232.5


def write_config(paths: Paths) -> None:
    paths.config.mkdir(parents=True)
    paths.codes.write_text("code_type,code,category,label\nCPT,74177,imaging,CT scan of abdomen and pelvis\n")
    paths.networks.write_text("network,display_name,product_type\ntestnet,Test Network,PPO\n")


def write_mrf(path) -> None:
    def price(rate: float, billing_class: str) -> dict:
        return {
            "setting": "outpatient",
            "negotiated_type": "negotiated",
            "negotiated_rate": rate,
            "expiration_date": "2999-12-31",
            "billing_class": billing_class,
        }

    groups = [
        {
            "provider_group_id": g,
            "network_name": ["Test"],
            "provider_groups": [
                {"npi": [npi(g)], "tin": {"type": "ein", "value": f"{g:02d}-0000000", "business_name": f"Provider {g}"}}
            ],
        }
        for g in [*HOSPITALS, *IMAGING]
    ]
    rates = [
        {"negotiated_prices": [price(hospital_rate(g), "institutional")], "provider_references": [g]} for g in HOSPITALS
    ]
    rates += [
        {"negotiated_prices": [price(imaging_rate(g), "professional")], "provider_references": [g]} for g in IMAGING
    ]
    mrf = {
        "reporting_entity_name": "Test Payer",
        "reporting_entity_type": "health insurance issuer",
        "last_updated_on": "2026-11-16",
        "version": "2.0.0",
        "provider_references": groups,
        "in_network": [
            {
                "negotiation_arrangement": "ffs",
                "name": "CT",
                "billing_code": "74177",
                "billing_code_type": "CPT",
                "billing_code_type_version": "2026",
                "description": "x",
                "negotiated_rates": rates,
            }
        ],
    }
    with gzip.open(path, "wt") as f:
        json.dump(mrf, f)


def write_reference(paths: Paths) -> None:
    groups = [*HOSPITALS, *IMAGING]
    paths.reference.mkdir(parents=True)
    pq.write_table(
        pa.table(
            {
                "npi": pa.array([npi(g) for g in groups], pa.int64()),
                "entity_type": pa.array([2] * len(groups), pa.int8()),
                "name": [f"Registry name {g}" for g in groups],
                "city": ["DALLAS"] * len(groups),
                "state": ["TX"] * len(groups),
                "zip5": [ZIP] * len(groups),
                "taxonomy": ["282N00000X" if g in HOSPITALS else "261QR0200X" for g in groups],
            }
        ),
        paths.reference / "nppes_providers.parquet",
    )
    pq.write_table(
        pa.table(
            {
                "zip5": [ZIP],
                "county_fips": ["48113"],
                "county_name": ["Dallas County"],
                "cbsa_code": ["19100"],
                "cbsa_title": [METRO],
                "area_type": ["Metropolitan Statistical Area"],
            }
        ),
        paths.reference / "zip_metro.parquet",
    )


def write_medicare(paths: Paths) -> None:
    general = [
        '"Facility ID","Facility Name","City/Town","State","ZIP Code","Hospital Type",'
        '"Hospital Ownership","Hospital overall rating"'
    ]
    general += [
        f'"45{g:04d}","Hospital {g}","Dallas","TX","{ZIP}","Acute Care Hospitals","Voluntary","{g % 5 + 1}"'
        for g in HOSPITALS
    ]
    enrollments = ['"ENROLLMENT ID","NPI","CCN"'] + [f'"E{g}","{npi(g)}","45{g:04d}"' for g in HOSPITALS]
    (paths.raw / "hospital_general_info.csv").write_text("\n".join(general) + "\n")
    (paths.raw / "hospital_enrollments.csv").write_text("\n".join(enrollments) + "\n")
    (paths.raw / "hospital_additional_npis.csv").write_text('"ENROLLMENT ID","NPI"\n"E1","9999999999"\n')


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    paths = Paths(tmp_path_factory.mktemp("project"))
    paths.raw.mkdir(parents=True)
    write_config(paths)
    write_mrf(paths.raw / "testnet.json.gz")
    write_reference(paths)
    write_medicare(paths)
    return {
        "paths": paths,
        "manifest": extract.run(paths.raw / "testnet.json.gz", "testnet", paths.codes, paths.extracted),
        "checks": warehouse.build(paths, memory="1GB", threads=1),
        "quality": quality.analyze(paths),
        "export": export.export(paths),
        "audit": audit.audit(paths),
    }


def test_extract_reconciles(built):
    m = built["manifest"]
    assert m["rate_rows_written"] == m["expected_rate_rows"] == 34
    assert m["orphan_provider_groups"] == 0


def test_warehouse_checks(built):
    c = built["checks"]
    assert (c["networks_loaded"], c["rate_rows"], c["businesses"], c["businesses_in_texas"]) == (1, 34, 34, 34)
    assert c["duplicate_fact_keys"] == 0
    assert c["comparisons"] == 1
    assert "Hospital=22" in c["businesses_by_type"] and "Imaging center=12" in c["businesses_by_type"]


def test_hospital_vs_imaging_center_ratio(built):
    findings = json.loads((built["paths"].site_data / "findings.json").read_text())
    assert len(findings) == 1
    assert (findings[0]["hospital_median"], findings[0]["other_median"], findings[0]["ratio"]) == (1575.0, 232.5, 6.77)


def test_quality_handles_too_little_data(built):
    q = built["quality"]
    assert q["coverage"]["hospitals_with_price_index"] == 0
    assert q["correlation_single_hospital"] == {"n": 0, "rho": None, "ci95": None}


def test_site_files(built):
    assert built["export"]["procedures_with_data"] == 1
    detail = json.loads((built["paths"].site_data / "procedure" / "74177.json").read_text())
    texas = next(m for m in detail["metros"] if m["metro"] == "All Texas")
    assert (texas["businesses"], texas["p50"]) == (22, 1575.0)  # imaging ranges count hospitals only
    assert any(m["metro"] == METRO for m in detail["metros"])
    lowest = [e["rate"] for e in detail["extremes"] if e["side"] == "lowest" and e["metro"] == "All Texas"]
    assert min(lowest) == 1050


def test_audit_covers_every_range(built):
    assert built["audit"]["totals"]["combinations"] == 1
