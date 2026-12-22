"""Generic math and statistical helpers for diagnostics."""

from __future__ import annotations

from collections.abc import Sequence
from math import sqrt


def mean_or_zero(values: Sequence[float]) -> float:
    """Arithmetic mean returning 0.0 for empty inputs."""
    if not values:
        return 0.0
    return sum(values) / len(values)


def ramp(value: float, low: float, high: float) -> float:
    """0 at or below *low*, 1 at or above *high*, linear in between."""
    return max(0.0, min(1.0, (value - low) / (high - low)))


def corr_abs(x_vals: Sequence[float], y_vals: Sequence[float]) -> float | None:
    """Absolute Pearson correlation of equally long sequences, at most 1.

    None under three points, or where one of them hardly varies.
    """
    n = len(x_vals)
    if n < 3:
        return None
    mx = sum(x_vals) / n
    my = sum(y_vals) / n
    cov = 0.0
    sx_sq = 0.0
    sy_sq = 0.0
    for x, y in zip(x_vals, y_vals, strict=True):
        dx = x - mx
        dy = y - my
        cov += dx * dy
        sx_sq += dx * dx
        sy_sq += dy * dy
    sx = sqrt(sx_sq)
    sy = sqrt(sy_sq)
    if sx <= 1e-9 or sy <= 1e-9:
        return None
    return min(1.0, abs(cov / (sx * sy)))


def weighted_percentile(pairs: Sequence[tuple[float, float]], q: float) -> float | None:
    """The value at share *q* (0 to 1) of the weight of *(value, weight)* pairs, if any."""
    ordered = sorted((value, weight) for value, weight in pairs if weight > 0)
    if not ordered:
        return None
    threshold = q * sum(weight for _, weight in ordered)
    cumulative = 0.0
    for value, weight in ordered:
        cumulative += weight
        if cumulative >= threshold:
            return value
    return ordered[-1][0]
