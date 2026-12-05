"""Where and when the diagnosed order was heard: its speeds, frequency, braking and presence."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from math import floor
from statistics import median
from typing import TYPE_CHECKING, cast

import numpy as np

from vibesensor.analysis.diagnosis.amplitudes import LocatedSamples
from vibesensor.analysis.phase_segmentation import BRAKING_MIN_DURATION_S, TimeSpanLookup
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.domain.order_match import OrderMatchObservation, heard_speed_range

if TYPE_CHECKING:
    from vibesensor.domain.test_run import TestRun


SPEED_BIN_KMH = 5.0

_PRESENCE_SLOT_S = 0.5

_PRESENT_LEVEL_RATIO = 0.5


def order_hz_per_kmh(candidate: Finding | None) -> float | None:
    """The finding's Hz per km/h where its speed is stated (``_reference_points``).

    Over its strongest speed band alone: an engine order heard through the
    gears runs at another Hz per km/h in each.
    """
    if candidate is None:
        return None
    ratios = [
        point.matched_hz / cast(float, point.speed_kmh)
        for point in _reference_points(candidate)
        if point.matched_hz > 0
    ]
    return median(ratios) if ratios else None


def _speed_band_bounds(band: str | None) -> tuple[float, float] | None:
    """``"60-70 km/h"`` as (60, 70); a steady drive's ``"50 km/h"`` as (50, 50)."""
    if not band:
        return None
    bounds = band.split(" ", 1)[0].split("-", 1)
    try:
        low = float(bounds[0])
        return low, float(bounds[1]) if len(bounds) > 1 else low
    except ValueError:
        return None


def reference_speed_kmh(candidate: Finding | None) -> float | None:
    """Median heard speed inside the finding's strongest speed band (else overall).

    Only speeds inside the range the order was heard across count, the range
    the report states next to this speed.
    """
    if candidate is None:
        return None
    points = _reference_points(candidate)
    if points:
        return median(cast(float, point.speed_kmh) for point in points)
    bounds = _speed_band_bounds(candidate.strongest_speed_band)
    return (bounds[0] + bounds[1]) / 2 if bounds is not None else None


def _reference_points(candidate: Finding) -> list[OrderMatchObservation]:
    """The heard matches the finding's speed is stated at: in its strongest speed band.

    All of them where none is in that band. Only those inside the speed range
    the order was heard across, with a speed.
    """
    heard_range = heard_speed_range(candidate.matched_points)
    points = [
        point
        for point in _heard_points(candidate)
        if point.speed_kmh is not None
        and point.speed_kmh > 0
        and (heard_range is None or heard_range[0] <= point.speed_kmh <= heard_range[1])
    ]
    bounds = _speed_band_bounds(candidate.strongest_speed_band)
    if bounds is not None:
        in_band = [
            point
            for point in points
            if bounds[0] <= cast(float, point.speed_kmh) < bounds[1] or point.speed_kmh == bounds[0]
        ]
        if in_band:
            return in_band
    return points


def matched_speed_range(candidate: Finding | None) -> tuple[float | None, float | None]:
    heard_range = heard_speed_range(candidate.matched_points) if candidate is not None else None
    return heard_range if heard_range is not None else (None, None)


def _heard_points(finding: Finding) -> Sequence[OrderMatchObservation]:
    """The finding's heard matches; all of them when none is heard."""
    return [point for point in finding.matched_points if point.heard] or finding.matched_points


def peak_frequency_hz(candidate: Finding | None) -> float | None:
    if candidate is None:
        return None
    if candidate.frequency_hz is not None:
        return candidate.frequency_hz
    head = candidate.order.split(" ", 1)[0]
    try:
        return float(head) if candidate.order.endswith("Hz") else None
    except ValueError:
        return None


def braking_spans(test_run: TestRun) -> list[tuple[float, float]]:
    """The time spans ``(start_t_s, end_t_s)`` the car spent on the brakes."""
    return [
        (segment.start_t_s, segment.end_t_s)
        for segment in test_run.driving_segments
        if segment.phase is DrivingPhase.BRAKING
        and segment.start_t_s is not None
        and segment.end_t_s is not None
    ]


def braked_in(braking: Sequence[tuple[float, float]]) -> bool:
    """The drive braked firmly from speed for long enough to show brake judder."""
    return sum(end - start for start, end in braking) >= BRAKING_MIN_DURATION_S


def order_presence_ratio(
    candidate: Finding | None,
    located: LocatedSamples,
    braking: Sequence[tuple[float, float]] = (),
) -> float | None:
    """Share of the moving drive in which the order was there, at a sensor that hears it.

    Counted over the whole drive in short time slots; brake judder over the
    time spent braking, the only time it can be there. The finding's match rate
    (rescued to its best location or speed band) does not say this, and each
    spectrum spans a few seconds, so it still shows a vibration that stopped
    seconds ago. A heard match counts when it reaches half the order's usual
    level there at that speed, i.e. the vibration filled most of that spectrum.
    """
    if candidate is None or candidate.evidence is None:
        return None
    if not candidate.matched_points:
        return candidate.evidence.presence_ratio
    brakes = candidate.suspected_source is VibrationSource.BRAKES
    in_braking = TimeSpanLookup(braking) if brakes else None
    samples = located.samples
    # A NaN (no) speed is not over 0.
    timed_moving = samples.t_s[(samples.speed_kmh > 0) & ~np.isnan(samples.t_s)].tolist()
    moving = {
        floor(t_s / _PRESENCE_SLOT_S)
        for t_s in timed_moving
        if in_braking is None or in_braking(t_s)
    }
    if not moving:
        return candidate.evidence.match_rate
    heard: dict[tuple[str, float], list[tuple[float, float]]] = defaultdict(list)
    for point in candidate.matched_points:
        location = point.location or ""
        if point.t_s is None or point.speed_kmh is None or point.speed_kmh <= 0:
            continue
        if not point.heard:
            continue
        speed_bin = floor(point.speed_kmh / SPEED_BIN_KMH)
        heard[(location, speed_bin)].append((point.t_s, point.amp))
    present: set[int] = set()
    for points in heard.values():
        usual = median(amp for _t_s, amp in points)
        present.update(
            floor(t_s / _PRESENCE_SLOT_S)
            for t_s, amp in points
            if amp >= _PRESENT_LEVEL_RATIO * usual
        )
    return len(present & moving) / len(moving)
