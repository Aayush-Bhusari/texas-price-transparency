"""Key results of the current pipeline, recorded to prove that a refactor changes nothing.

Run directly to (re)write golden.json from the current data:
    python tests/characterization/golden_metrics.py
Only rewrite it deliberately, when a result is meant to change.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "data" / "warehouse.duckdb"
SITE_DATA = ROOT / "site" / "data"
QUALITY = ROOT / "data" / "profile" / "hospital_quality.json"
GOLDEN = Path(__file__).with_name("golden.json")
VOLATILE_FILES = {"meta.json", "qa.json"}  # meta has today's date; qa comes from the later agent step


def canonical(obj):
    """Sort keys and list items so harmless reordering never changes the fingerprint."""
    if isinstance(obj, dict):
        return {k: canonical(obj[k]) for k in sorted(obj)}
    if isinstance(obj, list):
        return sorted((canonical(v) for v in obj), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(obj, float):
        return round(obj, 6)
    return obj


def site_fingerprint() -> str:
    h = hashlib.sha256()
    for path in sorted(p for p in SITE_DATA.rglob("*.json") if p.name not in VOLATILE_FILES):
        h.update(path.relative_to(SITE_DATA).as_posix().encode())
        h.update(json.dumps(canonical(json.loads(path.read_text())), sort_keys=True).encode())
    return h.hexdigest()


def compute() -> dict:
    con = duckdb.connect(str(DB), read_only=True)

    def one(sql: str):
        return con.execute(sql).fetchone()[0]

    manifests = [
        json.loads(p.read_text())
        for p in sorted((ROOT / "data" / "extracted").glob("network=*/snapshot=????-??-??/manifest.json"))
    ]
    quality = json.loads(QUALITY.read_text())
    ct = con.execute("""SELECT hospital_median, other_median FROM agg_hospital_vs_alternative
                        WHERE network = 'blue_choice_ppo' AND code = '74177'""").fetchone()
    return {
        "networks": len(manifests),
        "rate_rows": sum(m["rate_rows_written"] for m in manifests),
        "orphan_provider_groups": sum(m["orphan_provider_groups"] for m in manifests),
        "businesses": one("SELECT count(*) FROM dim_business"),
        "businesses_in_texas": one("SELECT count(*) FROM dim_business WHERE state = 'TX'"),
        "hospitals": one("SELECT count(*) FROM dim_business WHERE facility_type = 'Hospital'"),
        "fact_rows": one("SELECT count(*) FROM fact_business_price"),
        "comparisons": one("SELECT count(*) FROM agg_hospital_vs_alternative"),
        "ct_abdomen_pelvis_ppo": [round(ct[0], 2), round(ct[1], 2)],
        "rated_hospitals": quality["correlation_single_hospital"]["n"],
        "rho_single_hospital": quality["correlation_single_hospital"]["rho"],
        "rho_all_rated": quality["correlation_all_rated_avg"]["rho"],
        "rho_within_metro": quality["correlation_within_metro"]["rho"],
        "site_data_sha256": site_fingerprint(),
    }


if __name__ == "__main__":
    GOLDEN.write_text(json.dumps(compute(), indent=2) + "\n")
    print(GOLDEN.read_text())
