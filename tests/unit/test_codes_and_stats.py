"""Unit tests for the pure helpers: code normalisation, code list loading, price rows and rank correlation."""

import pytest

from pricetx.codes import load_codes, norm
from pricetx.extract import price_row
from pricetx.stats import ranks, spearman


def test_norm_strips_zero_padding_and_case():
    assert norm("ms-drg", "0470") == ("MS-DRG", "470")
    assert norm(" CPT ", "45378") == ("CPT", "45378")
    assert norm(None, None) == ("", "")


def test_norm_keeps_alphanumeric_codes():
    assert norm("HCPCS", "0001U") == ("HCPCS", "0001U")


def test_load_codes_keys_are_normalised(tmp_path):
    path = tmp_path / "codes.csv"
    path.write_text("code_type,code,category,label\nMS-DRG,0470,inpatient,Hip or knee\n")
    assert set(load_codes(path)) == {("MS-DRG", "470")}


def test_price_row_joins_lists_and_blanks_empty():
    price = {
        "negotiated_type": "negotiated",
        "billing_class": "professional",
        "setting": "outpatient",
        "negotiated_rate": 81.5,
        "expiration_date": "2999-12-31",
        "service_code": ["11", "22"],
    }
    row = price_row("CPT", "99203", "ffs", price)
    assert row[8] == "11,22"
    assert row[9] is None
    assert row[6] == 81.5


def test_ranks_average_ties():
    assert ranks([10, 20, 20, 30]) == [1.0, 2.5, 2.5, 4.0]


def test_spearman_perfect_and_inverse():
    x = [1, 2, 3, 4, 5, 6]
    assert spearman(x, [2, 4, 6, 8, 10, 12])["rho"] == 1.0
    assert spearman(x, [12, 10, 8, 6, 4, 2])["rho"] == -1.0


def test_spearman_ci_contains_estimate():
    result = spearman([1, 2, 3, 4, 5, 6, 7, 8], [2, 1, 4, 3, 6, 5, 8, 7])
    lo, hi = result["ci95"]
    assert lo <= result["rho"] <= hi


def test_spearman_too_few_points_returns_none():
    assert spearman([1, 2, 3], [3, 2, 1]) == {"n": 3, "rho": None, "ci95": None}
    assert spearman([], []) == {"n": 0, "rho": None, "ci95": None}


def test_spearman_constant_input_returns_none():
    assert spearman([4, 4, 4, 4, 4], [1, 2, 3, 4, 5])["rho"] is None


def test_spearman_rejects_mismatched_lengths():
    with pytest.raises(ValueError):
        spearman([1, 2, 3, 4], [1, 2, 3])
