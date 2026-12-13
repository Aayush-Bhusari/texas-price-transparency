"""Tests for pipeline.extract on a tiny hand-made file whose correct answers are known."""
import gzip
import json

import pyarrow.parquet as pq
import pytest

from pipeline.codes import norm
from pipeline.extract import run


def price(rate, ntype="negotiated", bclass="institutional", setting="outpatient"):
    return {"setting": setting, "negotiated_type": ntype, "negotiated_rate": rate,
            "expiration_date": "2999-12-31", "billing_class": bclass}


def group(gid, npis, name):
    return {"provider_group_id": gid, "network_name": ["Test"],
            "provider_groups": [{"npi": npis, "tin": {"type": "ein", "value": f"{gid}0-000", "business_name": name}}]}


def item(code_type, code, rates):
    return {"negotiation_arrangement": "ffs", "name": "x", "billing_code": code, "billing_code_type": code_type,
            "billing_code_type_version": "2026", "description": "x", "negotiated_rates": rates}


SAMPLE = {
    "reporting_entity_name": "Test Payer",
    "reporting_entity_type": "health insurance issuer",
    "last_updated_on": "2026-11-16",
    "version": "2.0.0",
    "provider_references": [
        group(1, [111, 222], "Alpha Clinic"),
        group(2, [333], "Beta Hospital"),
        group(3, [444], "Unused Group"),
    ],
    "in_network": [
        item("CPT", "45378", [
            {"negotiated_prices": [price(1000.0)], "provider_references": [1, 2]},
            {"negotiated_prices": [price(32.0, ntype="percentage")], "provider_references": [2, 99]},  # 99 = broken ref
        ]),
        item("MS-DRG", "0470", [  # zero-padded on purpose
            {"negotiated_prices": [price(25000, setting="inpatient")], "provider_references": [1]},
        ]),
        item("CPT", "12345", [  # not in our code list, must be skipped
            {"negotiated_prices": [price(5.0, bclass="professional")], "provider_references": [3]},
        ]),
    ],
}

CODES = "code_type,code,category,label\nCPT,45378,surgery,Colonoscopy\nMS-DRG,470,inpatient,Hip or knee replacement\n"


@pytest.fixture
def files(tmp_path):
    src = tmp_path / "sample.json.gz"
    with gzip.open(src, "wt") as f:
        json.dump(SAMPLE, f)
    codes = tmp_path / "codes.csv"
    codes.write_text(CODES)
    return src, codes, tmp_path / "out"


def partition(out):
    return out / "network=test" / "snapshot=2026-11-16"


def test_norm_strips_zero_padding():
    assert norm("ms-drg", "0470") == ("MS-DRG", "470")
    assert norm("CPT", "45378") == ("CPT", "45378")


def test_counts_and_reconciliation(files):
    m = run(*files[:1], "test", *files[1:])
    assert (m["items_seen"], m["items_kept"]) == (3, 2)
    assert m["rate_rows_written"] == m["expected_rate_rows"] == 5  # 1x2 + 1x2 + 1x1
    assert (m["provider_groups_used"], m["provider_groups_found"], m["orphan_provider_groups"]) == (3, 2, 1)
    assert m["provider_rows_written"] == 3  # group 1 has 2 NPIs, group 2 has 1; group 3 excluded


def test_parquet_contents(files):
    src, codes, out = files
    run(src, "test", codes, out)
    rates = pq.read_table(partition(out) / "rates.parquet").to_pylist()
    assert {r["billing_code"] for r in rates} == {"45378", "470"}
    drg = next(r for r in rates if r["billing_code"] == "470")
    assert isinstance(drg["negotiated_rate"], float) and drg["negotiated_rate"] == 25000.0
    providers = pq.read_table(partition(out) / "providers.parquet").to_pylist()
    assert sorted(p["npi"] for p in providers) == [111, 222, 333]
    assert "Unused Group" not in {p["business_name"] for p in providers}


def test_rerun_is_skipped_and_no_temp_left(files):
    src, codes, out = files
    first = run(src, "test", codes, out)
    stamp = (partition(out) / "rates.parquet").stat().st_mtime_ns
    second = run(src, "test", codes, out)
    assert second == first
    assert (partition(out) / "rates.parquet").stat().st_mtime_ns == stamp  # file untouched
    assert not any(p.name.endswith(".tmp") for p in partition(out).parent.iterdir())