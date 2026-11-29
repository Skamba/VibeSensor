"""Shared statistical helpers reused by diagnostics and boundary serializers."""

from __future__ import annotations


def mean_variance(values: list[float]) -> tuple[float | None, float | None]:
    """Return the mean and sample variance for *values*."""
    if not values:
        return None, None
    count = len(values)
    mean = sum(values) / count
    if count < 2:
        return mean, 0.0
    variance = sum((value - mean) ** 2 for value in values) / (count - 1)
    return mean, variance
