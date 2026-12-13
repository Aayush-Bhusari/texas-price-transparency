#!/usr/bin/env python3
"""Profile one CMS v2.0 in-network rate file (.json.gz) without loading it into memory.

Pass 1 reads only the provider_references lookup table, then stops.
Pass 2 streams every in_network item and tallies what the file contains.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import statistics
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import ijson

CHUNK = 1 << 20  # 1 MiB
HEADER_KEYS = {"version", "last_updated_on", "reporting_entity_name"}
STOP_EVENTS = {("provider_references", "end_array"), ("in_network", "start_array")}


@dataclass
class Range:
    """Running min/max/count per procedure, so individual prices are never stored."""

    lo: float = float("inf")
    hi: float = 0.0
    n: int = 0

    def add(self, x: float) -> None:
        self.lo, self.hi, self.n = min(self.lo, x), max(self.hi, x), self.n + 1


class CountingReader:
    """Wraps a stream and counts bytes read, giving uncompressed size and throughput."""

    def __init__(self, raw) -> None:
        self.raw, self.bytes = raw, 0

    def read(self, size: int = -1) -> bytes:
        data = self.raw.read(size)
        self.bytes += len(data)
        return data


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def read_provider_groups(path: Path) -> tuple[dict, set[int], int]:
    """Collect header fields and provider_group_ids, count NPIs, stop when the table ends."""
    header: dict = {}
    ids: set[int] = set()
    npis = 0
    with gzip.open(path, "rb") as f:
        for prefix, event, value in ijson.parse(f, use_float=True):
            if prefix == "provider_references.item.provider_group_id":
                ids.add(int(value))
            elif prefix == "provider_references.item.provider_groups.item.npi.item":
                npis += 1
            elif prefix in HEADER_KEYS:
                header[prefix] = value
            elif (prefix, event) in STOP_EVENTS:
                break
    return header, ids, npis


def scan_rates(path: Path, group_ids: set[int]) -> dict:
    """Stream every procedure and tally rate types, classes and broken references."""
    tally: Counter[str] = Counter()
    by = {k: Counter() for k in ("code_type", "arrangement", "negotiated_type", "billing_class", "setting")}
    orphans: set[int] = set()
    ranges: dict[str, Range] = {}

    with gzip.open(path, "rb") as gz:
        reader = CountingReader(gz)
        for item in ijson.items(reader, "in_network.item", use_float=True):
            tally["procedures"] += 1
            by["code_type"][item.get("billing_code_type")] += 1
            by["arrangement"][item.get("negotiation_arrangement")] += 1
            code = f'{item.get("billing_code_type")}:{item.get("billing_code")}'
            for group in item.get("negotiated_rates", []):
                tally["rate_groups"] += 1
                refs = group.get("provider_references") or []
                tally["provider_refs"] += len(refs)
                tally["inline_provider_groups"] += len(group.get("provider_groups") or [])
                orphans.update(r for r in refs if r not in group_ids)
                for price in group.get("negotiated_prices", []):
                    tally["prices"] += 1
                    ntype, bclass = price.get("negotiated_type"), price.get("billing_class")
                    by["negotiated_type"][ntype] += 1
                    by["billing_class"][bclass] += 1
                    by["setting"][price.get("setting")] += 1
                    rate = price.get("negotiated_rate") or 0
                    if ntype == "negotiated" and bclass == "institutional" and rate > 0:
                        ranges.setdefault(code, Range()).add(rate)

    return {"tally": tally, "by": by, "orphans": orphans, "ranges": ranges, "bytes": reader.bytes}


def variation(ranges: dict[str, Range], min_n: int = 10) -> dict:
    """Max/min price ratio per procedure, for procedures with at least min_n hospital dollar rates."""
    wide = sorted(((r.hi / r.lo, k, r) for k, r in ranges.items() if r.n >= min_n), reverse=True)
    if not wide:
        return {}
    return {
        "procedures_with_10plus_rates": len(wide),
        "median_max_to_min_ratio": round(statistics.median(x for x, _, _ in wide), 2),
        "top5": [{"code": k, "n": r.n, "min": r.lo, "max": r.hi, "ratio": round(x, 1)} for x, k, r in wide[:5]],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("path", type=Path, help="gzipped in-network JSON file")
    ap.add_argument("--out", type=Path, default=Path("data/profile"))
    args = ap.parse_args()

    t0 = time.perf_counter()
    header, group_ids, npis = read_provider_groups(args.path)
    t1 = time.perf_counter()
    scan = scan_rates(args.path, group_ids)
    t2 = time.perf_counter()

    gb = scan["bytes"] / 1e9
    report = {
        "file": args.path.name,
        "sha256": sha256(args.path),
        "ijson_backend": ijson.backend,
        "header": header,
        "compressed_gb": round(args.path.stat().st_size / 1e9, 3),
        "uncompressed_gb": round(gb, 2),
        "provider_groups": len(group_ids),
        "npi_entries": npis,
        "counts": dict(scan["tally"]),
        "orphan_refs_unique": len(scan["orphans"]),
        "breakdowns": {k: dict(v.most_common()) for k, v in scan["by"].items()},
        "variation_institutional_dollar": variation(scan["ranges"]),
        "seconds": {"pass1": round(t1 - t0, 1), "pass2": round(t2 - t1, 1)},
        "pass2_mb_per_s": round(gb * 1e3 / (t2 - t1), 1),
    }

    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / f"{args.path.name.removesuffix('.json.gz')}.json"
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()