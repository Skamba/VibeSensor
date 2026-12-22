"""Speed-profile helper functions shared across diagnostics modules."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from itertools import repeat
from math import sqrt

import numpy as np
import numpy.typing as npt

from vibesensor.analysis.constants import (
    CONSTANT_SPEED_STDDEV_KMH,
    CONSTANT_SPEED_STDDEV_RAMP_KMH,
    STEADY_SPEED_RANGE_KMH,
    STEADY_SPEED_RANGE_RAMP_KMH,
    STEADY_SPEED_STDDEV_KMH,
    STEADY_SPEED_STDDEV_RAMP_KMH,
)
from vibesensor.analysis.math_utils import ramp
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.domain.finding import speed_band_sort_key, speed_bin_label
from vibesensor.recording.sample_columns import SampleColumns, coded, first_seen
from vibesensor.summary.contracts import SpeedStatsResponse

# Fewer matched points than this in a speed bin say little about how hard it shakes there.
_MIN_POINTS_PER_BAND = 3
# A speed typed in by hand is not a measurement: every sample carries the set value.
_MANUAL_SPEED_SOURCES = frozenset({"manual", "fallback_manual"})


def speed_steadiness(stddev_kmh: float | None, range_kmh: float | None) -> float:
    """How steady the speed was, 0 to 1, for order confidence.

    1 within the steady-speed limits (stddev under 2 km/h and range under
    8 km/h), easing to 0 over the next 1 km/h of stddev and 4 km/h of range.
    """
    if stddev_kmh is None or range_kmh is None:
        return 0.0
    return min(
        1.0
        - ramp(
            stddev_kmh,
            STEADY_SPEED_STDDEV_KMH,
            STEADY_SPEED_STDDEV_KMH + STEADY_SPEED_STDDEV_RAMP_KMH,
        ),
        1.0
        - ramp(
            range_kmh,
            STEADY_SPEED_RANGE_KMH,
            STEADY_SPEED_RANGE_KMH + STEADY_SPEED_RANGE_RAMP_KMH,
        ),
    )


def speed_constancy(stddev_kmh: float | None) -> float:
    """How constant the speed was, 0 to 1: 1 under 0.5 km/h stddev, 0 from 1.0 km/h."""
    if stddev_kmh is None:
        return 0.0
    return 1.0 - ramp(
        stddev_kmh,
        CONSTANT_SPEED_STDDEV_KMH,
        CONSTANT_SPEED_STDDEV_KMH + CONSTANT_SPEED_STDDEV_RAMP_KMH,
    )


def run_speed_source(samples: SampleColumns) -> str | None:
    """The most common speed source among the moving samples.

    A run that never moved on a speed names the source it had anyway: a live
    source that never gave a speed (no GPS fix) marks its rows
    ``gps_unaligned`` / ``obd2_unaligned``, and the run keeps that marker.
    """
    source_of_source, sources = coded([source.strip().lower() for source in samples.speed_sources])
    source_of = source_of_source[samples.speed_source_of]
    named = np.array([bool(source) for source in sources], dtype=np.bool_)[source_of]
    moving = _most_common(source_of[named & (samples.speed_kmh > 0)], sources)
    if moving is not None:
        return moving
    standing = np.array([source != "none" for source in sources], dtype=np.bool_)[source_of]
    return _most_common(source_of[named & standing], sources)


def _most_common(codes: npt.NDArray[np.intp], names: Sequence[str]) -> str | None:
    """The name *codes* index most often; of equally common ones, the first to come."""
    if not codes.size:
        return None
    ordered, ordered_names = first_seen(codes, names)
    return ordered_names[int(np.argmax(np.bincount(ordered)))]


def speed_typed_in(speed_source: str | None) -> bool:
    """The run speed was entered by hand, not measured live (GPS/OBD-II)."""
    return speed_source in _MANUAL_SPEED_SOURCES


def speed_stats(speeds: Sequence[float], *, sample_count: int = 0) -> SpeedStatsResponse:
    """The stored statistics of *speeds*, the moving ones among *sample_count* samples."""
    if not speeds:
        return {
            "min_kmh": None,
            "max_kmh": None,
            "mean_kmh": None,
            "stddev_kmh": None,
            "range_kmh": None,
            "steady_speed": False,
            "sample_count": sample_count,
        }
    low, high = min(speeds), max(speeds)
    count = len(speeds)
    mean = sum(speeds) / count
    # The sample variance; one speed has none.
    variance = sum((speed - mean) ** 2 for speed in speeds) / (count - 1) if count > 1 else 0.0
    stddev = sqrt(variance)
    return {
        "min_kmh": low,
        "max_kmh": high,
        "mean_kmh": mean,
        "stddev_kmh": stddev,
        "range_kmh": high - low,
        "steady_speed": (stddev < STEADY_SPEED_STDDEV_KMH and high - low < STEADY_SPEED_RANGE_KMH),
        "sample_count": sample_count,
    }


def speed_stats_by_phase(
    samples: SampleColumns, per_sample_phases: Sequence[DrivingPhase]
) -> dict[str, SpeedStatsResponse]:
    """The speed statistics of each driving phase, in the order the drive meets them."""
    moving_speeds: dict[str, list[float]] = {}
    sample_counts: Counter[str] = Counter()
    for speed, phase in zip(samples.speed_kmh.tolist(), per_sample_phases, strict=True):
        sample_counts[phase.value] += 1
        speeds = moving_speeds.setdefault(phase.value, [])
        # A speed of NaN (none) is not over 0.
        if speed > 0:
            speeds.append(speed)
    return {
        phase: speed_stats(speeds, sample_count=sample_counts[phase])
        for phase, speeds in moving_speeds.items()
    }


def strongest_speed_band(
    points: Iterable[tuple[float, float]],
    *,
    only_band: str | None = None,
    weights: Sequence[float] | None = None,
) -> str | None:
    """The speed band (``80-90 km/h``) where the *points*' weighted mean amplitude is highest.

    The points are (speed, amplitude) pairs; those standing still or at no
    amplitude do not count. A mean, not a sum: lingering at one speed (a
    cruise, a long hold) does not make a vibration strongest there; where it
    shakes hardest does. A band with fewer than ``_MIN_POINTS_PER_BAND`` points
    counts only when no band has more.
    """
    total: dict[str, float] = defaultdict(float)
    weight: dict[str, float] = defaultdict(float)
    count: Counter[str] = Counter()
    for (speed, amp), point_weight in zip(points, weights or repeat(1.0), strict=False):
        if speed <= 0 or amp <= 0:
            continue
        label = speed_bin_label(speed)
        if only_band is not None and label != only_band:
            continue
        total[label] += amp * point_weight
        weight[label] += point_weight
        count[label] += 1
    eligible = [label for label in total if count[label] >= _MIN_POINTS_PER_BAND] or list(total)
    return max(
        eligible,
        key=lambda label: (total[label] / weight[label], speed_band_sort_key(label)),
        default=None,
    )
