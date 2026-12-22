"""Short histories of timestamped readings, looked up at an analysis window's time."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

__all__ = ["TimedValue", "append_timed_value", "value_at"]

_ALIGNMENT_TOLERANCE_S = 1.0
"""A reading further than this from the target time says nothing about it."""
_MAX_HISTORY_ITEMS = 128
_MAX_HISTORY_AGE_S = 30.0


@dataclass(frozen=True, slots=True)
class TimedValue:
    """One reading and the monotonic time it was taken."""

    value: float
    monotonic_s: float


def append_timed_value(
    history: tuple[TimedValue, ...], reading: TimedValue
) -> tuple[TimedValue, ...]:
    """*history* with *reading* added and its old readings dropped."""
    oldest_s = reading.monotonic_s - _MAX_HISTORY_AGE_S
    kept = tuple(old for old in history if old.monotonic_s >= oldest_s)
    return (*kept, reading)[-_MAX_HISTORY_ITEMS:]


def value_at(history: tuple[TimedValue, ...], target_s: float | None) -> float | None:
    """The value at *target_s*: interpolated between readings, else the nearest one.

    ``None`` when no reading lies within the alignment tolerance.
    """
    if target_s is None:
        return None
    index = bisect_left([reading.monotonic_s for reading in history], target_s)
    # The readings just before and just after the target, where they are near enough.
    near = [
        reading
        for reading in history[max(0, index - 1) : index + 1]
        if abs(reading.monotonic_s - target_s) <= _ALIGNMENT_TOLERANCE_S
    ]
    if not near:
        return None
    before, after = near[0], near[-1]
    span_s = after.monotonic_s - before.monotonic_s
    if span_s <= 0:
        return before.value
    ratio = (target_s - before.monotonic_s) / span_s
    return before.value + (after.value - before.value) * ratio
