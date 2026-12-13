"""Shoppable-service code list and code normalisation, shared across the pipeline."""
from __future__ import annotations

import csv
from pathlib import Path


def norm(code_type: str | None, code: str | None) -> tuple[str, str]:
    """Normalise so '0470' and '470' match; some files zero-pad numeric codes."""
    code = (code or "").strip()
    if code.isdigit():
        code = code.lstrip("0") or "0"
    return (code_type or "").strip().upper(), code


def load_codes(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    """Read config/shoppable_codes.csv into {(code_type, code): row}."""
    with path.open(newline="") as f:
        return {norm(r["code_type"], r["code"]): r for r in csv.DictReader(f)}