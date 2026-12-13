"""Tests for the rank-correlation helpers in pipeline.hospital_quality."""
from pipeline.hospital_quality import ranks, spearman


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