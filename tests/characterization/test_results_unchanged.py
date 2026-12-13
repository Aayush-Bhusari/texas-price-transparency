"""Fails if any locked result differs from golden.json. Skips where the real data is not present (e.g. CI)."""

import json

import pytest
from golden_metrics import DB, GOLDEN, compute

pytestmark = pytest.mark.skipif(not DB.exists(), reason="needs the real warehouse in data/")


def test_results_match_golden():
    golden = json.loads(GOLDEN.read_text())
    current = compute()
    changed = {k: {"golden": golden.get(k), "now": v} for k, v in current.items() if golden.get(k) != v}
    assert not changed, f"results changed: {json.dumps(changed, indent=2)}"
