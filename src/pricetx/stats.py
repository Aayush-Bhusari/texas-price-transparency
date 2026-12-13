"""Dependency-free rank correlation used by the hospital price vs quality analysis."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

MIN_POINTS = 4  # the Fisher z interval divides by sqrt(n - 3)


def ranks(values: Sequence[float]) -> list[float]:
    """Rank values from 1, giving tied values their average rank."""
    order = sorted(range(len(values)), key=values.__getitem__)
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def pearson(x: Sequence[float], y: Sequence[float]) -> float | None:
    """Pearson correlation, or None when either input has no variation."""
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx == 0 or syy == 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def spearman(x: Sequence[float], y: Sequence[float]) -> dict[str, Any]:
    """Spearman correlation with an approximate 95% confidence interval (Fisher z, Fieller standard error).

    Returns rho and ci95 as None when there are fewer than MIN_POINTS pairs or an input is constant.
    """
    if len(x) != len(y):
        raise ValueError(f"x and y must have the same length, got {len(x)} and {len(y)}")
    n = len(x)
    empty: dict[str, Any] = {"n": n, "rho": None, "ci95": None}
    if n < MIN_POINTS:
        return empty
    rho = pearson(ranks(x), ranks(y))
    if rho is None:
        return empty
    z = math.atanh(max(min(rho, 0.999999), -0.999999))
    se = 1.06 / math.sqrt(n - 3)
    return {
        "n": n,
        "rho": round(rho, 3),
        "ci95": [round(math.tanh(z - 1.96 * se), 3), round(math.tanh(z + 1.96 * se), 3)],
    }
