#!/usr/bin/env python3
"""Extract shoppable-service rates and their providers from one CMS v2.0 in-network file.

Pass 1 streams in_network items, keeps the configured codes, writes rates.parquet in batches
and remembers which provider groups those rates point to.
Pass 2 rereads only the provider_references table and writes providers.parquet for those groups.
manifest.json records counts and the file's SHA-256, so the same file is never processed twice.

Usage: python -m pipeline.extract data/raw/myblue_hmo.json.gz --network myblue_hmo
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import shutil
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import ijson
import pyarrow as pa
import pyarrow.parquet as pq

from pipeline.codes import load_codes, norm

log = logging.getLogger("extract")

BATCH_ROWS = 500_000
CHUNK = 1 << 20
REF = "provider_references.item"
STOP_EVENTS = {("provider_references", "end_array"), ("in_network", "start_array")}
TIN_FIELDS = {"type": "type", "value": "value", "business_name": "name"}

RATE_SCHEMA = pa.schema([
    ("billing_code_type", pa.string()),
    ("billing_code", pa.string()),
    ("negotiation_arrangement", pa.string()),
    ("negotiated_type", pa.string()),
    ("billing_class", pa.string()),
    ("setting", pa.string()),
    ("negotiated_rate", pa.float64()),
    ("expiration_date", pa.string()),
    ("service_code", pa.string()),
    ("billing_code_modifier", pa.string()),
    ("provider_group_id", pa.int64()),
])
PROVIDER_SCHEMA = pa.schema([
    ("provider_group_id", pa.int64()),
    ("npi", pa.int64()),
    ("tin_type", pa.string()),
    ("tin_value", pa.string()),
    ("business_name", pa.string()),
])


class BatchWriter:
    """Buffers rows column by column and flushes to Parquet every BATCH_ROWS rows."""

    def __init__(self, path: Path, schema: pa.Schema) -> None:
        self.schema = schema
        self.writer = pq.ParquetWriter(path, schema, compression="zstd")
        self.cols: dict[str, list] = {name: [] for name in schema.names}
        self.pending = 0
        self.rows = 0

    def add(self, row: tuple) -> None:
        for col, value in zip(self.cols.values(), row):
            col.append(value)
        self.pending += 1
        if self.pending >= BATCH_ROWS:
            self.flush()

    def flush(self) -> None:
        if self.pending:
            self.writer.write_table(pa.table(self.cols, schema=self.schema))
            self.rows += self.pending
            self.pending = 0
            for col in self.cols.values():
                col.clear()

    def close(self) -> int:
        self.flush()
        self.writer.close()
        return self.rows


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def snapshot_date(path: Path) -> str:
    """Read last_updated_on from the file header without scanning the body."""
    with gzip.open(path, "rb") as f:
        for prefix, event, value in ijson.parse(f):
            if prefix == "last_updated_on":
                return value
            if (prefix, event) in STOP_EVENTS or prefix == REF:
                break
    raise ValueError(f"{path}: no last_updated_on in header")


def extract_rates(path: Path, wanted: set[tuple[str, str]], out: Path) -> tuple[Counter, set[int]]:
    """Pass 1: write one row per (price, provider group) for the wanted codes."""
    stats: Counter[str] = Counter()
    used_groups: set[int] = set()
    writer = BatchWriter(out, RATE_SCHEMA)
    with gzip.open(path, "rb") as f:
        for item in ijson.items(f, "in_network.item", use_float=True):
            stats["items_seen"] += 1
            ctype, code = norm(item.get("billing_code_type"), item.get("billing_code"))
            if (ctype, code) not in wanted:
                continue
            stats["items_kept"] += 1
            arrangement = item.get("negotiation_arrangement")
            for group in item.get("negotiated_rates", []):
                refs = [int(r) for r in group.get("provider_references") or []]
                if group.get("provider_groups"):
                    stats["inline_groups_skipped"] += 1  # unused by BCBSTX; counted so it can't hide
                used_groups.update(refs)
                for p in group.get("negotiated_prices", []):
                    stats["prices_kept"] += 1
                    stats["expected_rate_rows"] += len(refs)
                    base = (
                        ctype, code, arrangement,
                        p.get("negotiated_type"), p.get("billing_class"), p.get("setting"),
                        p.get("negotiated_rate"), p.get("expiration_date"),
                        ",".join(p.get("service_code") or []) or None,
                        ",".join(p.get("billing_code_modifier") or []) or None,
                    )
                    for ref in refs:
                        writer.add((*base, ref))
    stats["rate_rows_written"] = writer.close()
    return stats, used_groups


def iter_provider_groups(path: Path, wanted: set[int]) -> Iterator[tuple[int, list[dict]]]:
    """Pass 2: yield (group_id, groups) for wanted groups; stop when the table ends."""
    gid, groups, cur = None, [], {}
    with gzip.open(path, "rb") as f:
        for prefix, event, value in ijson.parse(f):
            if prefix == REF and event == "start_map":
                gid, groups = None, []
            elif prefix == f"{REF}.provider_group_id":
                gid = int(value)
            elif prefix == f"{REF}.provider_groups.item":
                if event == "start_map":
                    cur = {"npi": [], "type": None, "value": None, "name": None}
                elif event == "end_map":
                    groups.append(cur)
            elif prefix == f"{REF}.provider_groups.item.npi.item":
                cur["npi"].append(int(value))
            elif prefix.startswith(f"{REF}.provider_groups.item.tin."):
                field = TIN_FIELDS.get(prefix.rsplit(".", 1)[1])
                if field:
                    cur[field] = value
            elif prefix == REF and event == "end_map":
                if gid in wanted:
                    yield gid, groups
            elif (prefix, event) in STOP_EVENTS:
                return


def extract_providers(path: Path, wanted: set[int], out: Path) -> tuple[int, set[int]]:
    found: set[int] = set()
    writer = BatchWriter(out, PROVIDER_SCHEMA)
    for gid, groups in iter_provider_groups(path, wanted):
        found.add(gid)
        for g in groups:
            for npi in g["npi"]:
                writer.add((gid, npi, g["type"], g["value"], g["name"]))
    return writer.close(), found


def run(path: Path, network: str, codes: Path, out_root: Path, force: bool = False) -> dict:
    digest = sha256(path)
    out = out_root / f"network={network}" / f"snapshot={snapshot_date(path)}"
    manifest_path = out / "manifest.json"
    if manifest_path.exists() and not force:
        old = json.loads(manifest_path.read_text())
        if old.get("sha256") == digest:
            log.info("already extracted %s (same SHA-256), skipping", path.name)
            return old

    tmp = out.with_name(out.name + ".tmp")  # write here first so a crash never leaves half output
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)

    t0 = time.perf_counter()
    stats, used = extract_rates(path, set(load_codes(codes)), tmp / "rates.parquet")
    t1 = time.perf_counter()
    provider_rows, found = extract_providers(path, used, tmp / "providers.parquet")
    t2 = time.perf_counter()

    if stats["rate_rows_written"] != stats["expected_rate_rows"]:
        raise RuntimeError(f"row mismatch: wrote {stats['rate_rows_written']}, expected {stats['expected_rate_rows']}")

    manifest = {
        "file": path.name,
        "sha256": digest,
        "network": network,
        "snapshot": out.name.split("=", 1)[1],
        "codes_file": str(codes),
        **stats,
        "provider_groups_used": len(used),
        "provider_groups_found": len(found),
        "orphan_provider_groups": len(used - found),
        "provider_rows_written": provider_rows,
        "seconds": {"rates": round(t1 - t0, 1), "providers": round(t2 - t1, 1)},
    }
    (tmp / "manifest.json").write_text(json.dumps(manifest, indent=2))
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)
    log.info("wrote %s", out)
    return manifest


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", type=Path, help="gzipped in-network JSON file")
    ap.add_argument("--network", required=True, help="short network name, e.g. myblue_hmo")
    ap.add_argument("--codes", type=Path, default=Path("config/shoppable_codes.csv"))
    ap.add_argument("--out", type=Path, default=Path("data/extracted"))
    ap.add_argument("--force", action="store_true", help="re-extract even if already done")
    args = ap.parse_args()
    print(json.dumps(run(args.path, args.network, args.codes, args.out, args.force), indent=2))


if __name__ == "__main__":
    main()