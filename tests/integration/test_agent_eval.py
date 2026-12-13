"""Every eval question resolves to a correct answer from the real website data and warehouse."""

import pytest

from pricetx.agent.evaluate import check
from pricetx.settings import Paths

PATHS = Paths()
pytestmark = pytest.mark.skipif(
    not (PATHS.warehouse.exists() and (PATHS.site_data / "meta.json").exists()),
    reason="needs data/warehouse.duckdb and site/data (make all)",
)


def test_all_25_questions_have_an_expected_answer():
    resolved = {qid: (kind, value) for qid, kind, value in check(PATHS)}
    assert len(resolved) == 25
    assert sum(kind == "refuse" for kind, _ in resolved.values()) == 4
    assert all(value is not None for kind, value in resolved.values() if kind != "refuse")


def test_known_finding_is_the_expected_answer():
    resolved = {qid: value for qid, _, value in check(PATHS)}
    assert resolved["ct_abdomen_dallas_ppo"] == 3412.26
