#!/usr/bin/env python3
"""Count how many prices each shoppable code has in one in-network file.

Shows which procedures have enough data to analyse before the real pipeline is built.
"""
from __future__ import annotations

import argparse
import csv
import gzip
from collections import Counter, defaultdict
from pathlib import Path

import ijson


def norm(code_type: str | None, code: str | None) -> tuple[str, str]:
    """Normalise so '0470' and '470' match; some files zero-pad numeric codes."""
    code = (code or "").strip()
    if code.isdigit():
        code = code.lstrip("0") or "0"
    return (code_type or "").strip().upper(), code


def load_codes(path: Path) -> dict[tuple[str, str], dict]:
    with path.open(newline="") as f:
        return {norm(r["code_type"], r["code"]): r for r in csv.DictReader(f)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("path", type=Path, help="gzipped in-network JSON file")
    ap.add_argument("--codes", type=Path, default=Path("config/shoppable_codes.csv"))
    args = ap.parse_args()

    wanted = load_codes(args.codes)
    stats: dict[tuple[str, str], Counter] = defaultdict(Counter)
    raw_forms: dict[tuple[str, str], set[str]] = defaultdict(set)

    with gzip.open(args.path, "rb") as f:
        for item in ijson.items(f, "in_network.item", use_float=True):
            key = norm(item.get("billing_code_type"), item.get("billing_code"))
            if key not in wanted:
                continue
            raw_forms[key].add(item.get("billing_code"))
            s = stats[key]
            for group in item.get("negotiated_rates", []):
                n_refs = len(group.get("provider_references") or [])
                for p in group.get("negotiated_prices", []):
                    s[f'{p.get("negotiated_type")}|{p.get("billing_class")}'] += 1
                    s["provider_pairs"] += n_refs

    cols = [("negotiated|institutional", "hosp_$"), ("negotiated|professional", "doc_$"),
            ("percentage|institutional", "hosp_%"), ("per diem|institutional", "per_diem")]
    print(f"{'type':7}{'code':7}{'category':11}" + "".join(f"{h:>10}" for _, h in cols)
          + f"{'prov_pairs':>12}  label")
    for key, row in wanted.items():
        s = stats.get(key, Counter())
        print(f"{key[0]:7}{key[1]:7}{row['category']:11}" + "".join(f"{s[c]:>10}" for c, _ in cols)
              + f"{s['provider_pairs']:>12}  {row['label'][:45]}")

    missing = [f"{t}:{c}" for t, c in wanted if (t, c) not in stats]
    print(f"\nfound {len(wanted) - len(missing)}/{len(wanted)} codes; missing: {missing or 'none'}")
    print("raw DRG forms seen:", sorted(v for k, vs in raw_forms.items() if k[0] == "MS-DRG" for v in vs))


if __name__ == "__main__":
    main()