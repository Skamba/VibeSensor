"""The guided steps the drive shows were done, and what the neutral coast-down decided."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np

from vibesensor.analysis.constants import MIN_ORDER_TRACKING_SLOPE
from vibesensor.analysis.diagnosis.amplitudes import LocatedSamples
from vibesensor.analysis.diagnosis.references import RunReferences
from vibesensor.analysis.guided_steps import guided_step_done
from vibesensor.analysis.orders.tracking import frequency_tracking_slope
from vibesensor.domain.finding import Finding
from vibesensor.domain.order_match import trend_moves
from vibesensor.recording.sample_columns import SampleColumns
from vibesensor.summary.diagnosis_contracts import GuidedPhaseValue, SpeedDependenceValue

if TYPE_CHECKING:
    from vibesensor.recording.run_schema import RunGuidedPhase


_MIN_COAST_SAMPLES = 4

# Engine revs take a moment to drop after the shift to neutral, and each
# spectrum still holds the seconds before it: skip the start of the coast-down.
_COAST_SETTLE_S = 3.0

_MIN_PRESENCE_OUTSIDE_COAST = 0.3

_FOLLOWS_ROAD_SPEED_RATIO = 0.6

_FOLLOWS_ENGINE_RATIO = 0.3


def guided_steps_done(
    phases: Sequence[RunGuidedPhase],
    samples: SampleColumns,
    braking: Sequence[tuple[float, float]],
    refs: RunReferences,
) -> list[RunGuidedPhase]:
    """The tapped guided steps whose window the run's measured speed shows done."""
    if refs.manual_speed:
        return []
    known = ~np.isnan(samples.t_s) & ~np.isnan(samples.speed_kmh)
    by_time = dict(zip(samples.t_s[known].tolist(), samples.speed_kmh[known].tolist(), strict=True))
    speeds = sorted(by_time.items())
    return [phase for phase in phases if guided_step_done(phase, speeds, braking)]


def guided_phase_names(phases: Sequence[RunGuidedPhase]) -> list[GuidedPhaseValue]:
    names: list[GuidedPhaseValue] = []
    for phase in phases:
        if phase.phase not in names:
            names.append(phase.phase)
    return names


def coast_down_speed_dependence(
    candidate: Finding | None,
    located: LocatedSamples,
    phases: Sequence[RunGuidedPhase],
) -> SpeedDependenceValue | None:
    """Whether the diagnosed order kept going while coasting in neutral (guided test).

    In neutral the engine drops to idle while road speed carries on, so a
    wheel or driveline order stays present and an engine order disappears.
    Compares the order's presence at its strongest location inside the guided
    coast-down window (after it settles) with its presence during the rest of
    the run. Only heard matches count: once an engine order is gone, road
    noise still lands near its predicted path from time to time.
    """
    if candidate is None or not candidate.matched_points:
        return None
    windows = [
        (phase.start_t_s, phase.end_t_s if phase.end_t_s is not None else float("inf"))
        for phase in phases
        if phase.phase == "coast_down"
    ]
    settled = [(start + _COAST_SETTLE_S, end) for start, end in windows]
    if not windows:
        return None
    by_location = Counter(point.location for point in candidate.matched_points if point.heard)
    if not by_location:
        return None
    location = by_location.most_common(1)[0][0]

    def in_window(t_s: float, spans: Sequence[tuple[float, float]]) -> bool:
        return any(start <= t_s < end for start, end in spans)

    def split(times: Sequence[float]) -> tuple[int, int]:
        """Count *times* inside the settled coast-down and outside any coast-down."""
        inside = sum(1 for t_s in times if in_window(t_s, settled))
        outside = sum(1 for t_s in times if not in_window(t_s, windows))
        return inside, outside

    rows = located.rows_at(location)
    times = located.samples.t_s[rows]
    speeds = located.samples.speed_kmh[rows]
    # A NaN (no) speed is not over 0.
    inside, outside = split(times[~np.isnan(times) & (speeds > 0)].tolist())
    if inside < _MIN_COAST_SAMPLES or outside < _MIN_COAST_SAMPLES:
        return None
    timed = [
        (point.t_s, point)
        for point in candidate.matched_points
        if point.location == location and point.t_s is not None and point.heard
    ]
    matched_inside, matched_outside = split([t_s for t_s, _point in timed])
    coast_points = [point for t_s, point in timed if in_window(t_s, settled)]
    known = ~np.isnan(times) & ~np.isnan(speeds)
    coast_speeds = [
        (t_s, speed)
        for t_s, speed in zip(times[known].tolist(), speeds[known].tolist(), strict=True)
        if in_window(t_s, settled)
    ]
    slope = (
        frequency_tracking_slope(
            np.array([point.predicted_hz for point in coast_points], dtype=np.float64),
            np.array([point.matched_hz for point in coast_points], dtype=np.float64),
        )
        if trend_moves(coast_speeds)
        else None
    )
    if slope is not None and slope < MIN_ORDER_TRACKING_SLOPE:
        # A fixed tone near the order's path while coasting, not the order.
        matched_inside = 0
    present_inside = matched_inside / inside
    present_outside = matched_outside / outside
    if present_outside < _MIN_PRESENCE_OUTSIDE_COAST:
        return None
    ratio = present_inside / present_outside
    if ratio >= _FOLLOWS_ROAD_SPEED_RATIO:
        return "vehicle_speed"
    if ratio <= _FOLLOWS_ENGINE_RATIO:
        return "engine_speed"
    return None
