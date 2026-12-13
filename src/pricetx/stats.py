"""Dependency-free rank correlation used by the hospital price vs quality analysis."""

from __future__ import annotations

import math
from collections.abc import Sequence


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


def pearson(x: Sequence[float], y: Sequence[float]) -> float:
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    return sxy / math.sqrt(sxx * syy)


def spearman(x: Sequence[float], y: Sequence[float]) -> dict:
    """Spearman correlation with an approximate 95% confidence interval (Fisher z, Fieller standard error)."""
    n = len(x)
    rho = pearson(ranks(x), ranks(y))
    z = math.atanh(max(min(rho, 0.999999), -0.999999))
    se = 1.06 / math.sqrt(n - 3)
    return {
        "n": n,
        "rho": round(rho, 3),
        "ci95": [round(math.tanh(z - 1.96 * se), 3), round(math.tanh(z + 1.96 * se), 3)],
    }
