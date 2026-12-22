"""Driving-phase segmentation for diagnostic runs.

Classifies each sample in a run into one of:
  IDLE, ACCELERATION, CRUISE, DECELERATION, BRAKING, COAST_DOWN, SPEED_UNKNOWN

The speed slope comes from the run's speed readings on the time axis, so rows
from several sensors and a GPS/OBD speed staircase do not upset it. BRAKING is
deceleration too firm for a car coasting in gear (see ``BRAKING_MIN_DECEL_G``).

Phase information helps the findings engine decide which samples are
diagnostically meaningful and which should be down-weighted.

Samples where GPS speed is unavailable (``speed_kmh is None``) are initially
classified as ``SPEED_UNKNOWN``.  A post-classification interpolation step
re-assigns unknown-speed gaps that are surrounded by moving phases so that
GPS dropouts do not silently discard valid vibration data (issue #287).
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable, Sequence
from itertools import accumulate, repeat
from operator import mul

from vibesensor.common.units import MPS_TO_KMH, STANDARD_GRAVITY_MPS2
from vibesensor.domain.driving_segment import DrivingPhase, DrivingSegment
from vibesensor.recording.sample_columns import SampleColumns, optional_floats
from vibesensor.summary.contracts import PhaseInfoResponse

# Thresholds (tuneable)
_IDLE_SPEED_KMH = 3.0  # below this → IDLE
_ACCEL_THRESHOLD_KMH_S = 1.5  # positive speed derivative
_DECEL_THRESHOLD_KMH_S = -1.5  # negative speed derivative
_COAST_DOWN_MAX_KMH = 15.0  # deceleration below this speed → coast-down
# The speed slope is a least-squares fit over the speed readings within this
# many seconds of each reading, on the time axis rather than row by row: rows
# from several sensors share or interleave timestamps, and GPS/OBD speed
# arrives as a staircase that holds each reading for up to a second. On a 1 Hz
# GPS whose fixes land on irregular rows, the slope over +-1.5 s wobbled by up
# to about 20 %; over +-2.5 s it wobbles by about 9 %.
_SLOPE_HALF_WINDOW_S = 2.5
_SLOPE_MIN_POINTS = 3

# Braking (see "Braking" in docs/analysis_pipeline.md). Neither GPS nor OBD-II
# reports the brake pedal, so braking is told from coasting by how fast the car
# sheds speed. Rolling resistance, aerodynamic drag and engine drag in gear slow
# a car at about 0.05-0.1 g (0.15 g at most in a low gear at high revs); a stop
# on the brakes sheds 0.2-0.4 g. From 0.2 g (7.1 km/h per second), sustained,
# the car is on the brakes. The detector accepts from 0.19 g, so a stop at
# exactly 0.2 g is not lost to a slope fit over a GPS staircase or a speed
# rounded to whole km/h (OBD-II).
_STANDARD_GRAVITY_KMH_PER_S = STANDARD_GRAVITY_MPS2 * MPS_TO_KMH
BRAKING_MIN_DECEL_G = 0.19
_BRAKING_THRESHOLD_KMH_S = -BRAKING_MIN_DECEL_G * _STANDARD_GRAVITY_KMH_PER_S
# A braking spell must last one analysis spectrum (2.56 s at 800 Hz) to show
# in one, and a jump between two speed readings (a GPS glitch) is not braking:
# the slope fit smears a jump over less than this.
BRAKING_MIN_DURATION_S = 2.5
# Real braking lowers the speed reading again and again (a 1 Hz GPS fix at
# least twice in 2.5 s); a jump lowers it once.
_BRAKING_MIN_SPEED_DROPS = 2
# The braking readings of one spell lie this close together in time; a gap in
# the readings or a reading whose slope wobbles above the threshold for up to
# this long does not split a stop in two.
_BRAKING_MAX_GAP_S = 1.0
# A braking spell found in the readings up to some time can no longer grow, or
# merge with the next one, once that time is this far past its end: the
# readings within the gap after it then have final slopes (half a window after
# them), with half a second to spare.
BRAKING_SETTLED_AFTER_S = _BRAKING_MAX_GAP_S + _SLOPE_HALF_WINDOW_S + 0.5


def _speed_series(
    times: Sequence[float | None], speeds: Sequence[float | None]
) -> list[tuple[float, float]]:
    """The run's speed readings on the time axis: one ``(t_s, speed)`` per timestamp.

    Rows from several sensors at one timestamp read the same speed source; their
    mean stands for that moment.
    """
    by_time: dict[float, list[float]] = {}
    for t_s, speed in zip(times, speeds, strict=True):
        if t_s is None or speed is None:
            continue
        if not (math.isfinite(t_s) and math.isfinite(speed)):
            continue
        by_time.setdefault(t_s, []).append(speed)
    return [(t_s, sum(speeds) / len(speeds)) for t_s, speeds in sorted(by_time.items())]


def speed_slopes_kmh_s(
    series: Sequence[tuple[float, float]],
    *,
    half_window_s: float = _SLOPE_HALF_WINDOW_S,
) -> list[float | None]:
    """Least-squares speed slope (km/h per second) around each reading of *series*.

    *series* is sorted by time. A reading with fewer than three readings, or
    less than one second of readings, around it has no slope.
    """
    # Same arithmetic, in the same order, as the plain least-squares sums; only the
    # per-reading Python overhead is cut (slices of flat lists instead of tuples).
    times = [t_s for t_s, _speed in series]
    speeds = [speed for _t_s, speed in series]
    min_span_s = half_window_s * (2.0 / 3.0)
    slopes: list[float | None] = []
    lo = 0
    hi = 0
    n = len(times)
    for t_s in times:
        while times[lo] < t_s - half_window_s:
            lo += 1
        while hi < n and times[hi] <= t_s + half_window_s:
            hi += 1
        count = hi - lo
        if count < _SLOPE_MIN_POINTS or times[hi - 1] - times[lo] < min_span_s:
            slopes.append(None)
            continue
        window_t = times[lo:hi]
        window_v = speeds[lo:hi]
        mean_t = sum(window_t) / count
        mean_v = sum(window_v) / count
        dev_t = [t - mean_t for t in window_t]
        var_t = sum(map(pow, dev_t, repeat(2, count)))
        cov = sum(map(mul, dev_t, [v - mean_v for v in window_v]))
        slopes.append(cov / var_t if var_t > 0 else None)
    return slopes


class TimeSpanLookup:
    """Whether a time lies in any closed span ``(start, end)``: a binary search per call.

    The spans need not be sorted or disjoint: among the spans starting at or before
    the time, the furthest-reaching end decides. A NaN bound never matches.
    """

    __slots__ = ("_reach", "_starts")

    def __init__(self, spans: Iterable[tuple[float, float]]) -> None:
        ordered = sorted((start, end) for start, end in spans if start == start and end == end)
        self._starts = [start for start, _end in ordered]
        self._reach = list(accumulate((end for _start, end in ordered), max))

    def __call__(self, t_s: float | None) -> bool:
        if t_s is None:
            return False
        before = bisect_right(self._starts, t_s)
        return before > 0 and self._reach[before - 1] >= t_s


def braking_intervals(
    series: Sequence[tuple[float, float]],
    slopes: Sequence[float | None],
) -> list[tuple[float, float]]:
    """Time spans ``(start_t_s, end_t_s)`` where the car was on the brakes.

    The speed falls at ``BRAKING_MIN_DECEL_G`` or more, above coast-down speed,
    for ``BRAKING_MIN_DURATION_S`` or more, the speed reading dropping again and
    again. Braking readings at most ``_BRAKING_MAX_GAP_S`` apart belong to one
    spell, whatever lies between them.
    """
    intervals: list[tuple[float, float]] = []
    run: list[tuple[float, float]] = []

    def close_run() -> None:
        if not run or run[-1][0] - run[0][0] < BRAKING_MIN_DURATION_S:
            return
        drops = 0
        last = run[0][1]
        for _t_s, speed in run[1:]:
            if speed < last:
                drops += 1
            if speed != last:
                last = speed
        if drops >= _BRAKING_MIN_SPEED_DROPS:
            intervals.append((run[0][0], run[-1][0]))

    for (t_s, speed), slope in zip(series, slopes, strict=True):
        braking = (
            slope is not None and slope <= _BRAKING_THRESHOLD_KMH_S and speed >= _COAST_DOWN_MAX_KMH
        )
        if run and t_s - run[-1][0] > _BRAKING_MAX_GAP_S:
            close_run()
            run = []
        if braking:
            run.append((t_s, speed))
    close_run()
    return intervals


def classify_sample_phase(
    speed_kmh: float | None,
    speed_deriv_kmh_s: float | None,
    *,
    braking: bool = False,
) -> DrivingPhase:
    """Classify a single sample into a driving phase.

    *braking* says the sample lies in a braking spell (``braking_intervals``).
    """
    if speed_kmh is None:
        return DrivingPhase.SPEED_UNKNOWN
    if speed_kmh < _IDLE_SPEED_KMH:
        return DrivingPhase.IDLE
    if braking and speed_kmh >= _COAST_DOWN_MAX_KMH:
        return DrivingPhase.BRAKING

    if speed_deriv_kmh_s is not None:
        if speed_deriv_kmh_s > _ACCEL_THRESHOLD_KMH_S:
            return DrivingPhase.ACCELERATION
        if speed_deriv_kmh_s < _DECEL_THRESHOLD_KMH_S:
            if speed_kmh < _COAST_DOWN_MAX_KMH:
                return DrivingPhase.COAST_DOWN
            return DrivingPhase.DECELERATION

    return DrivingPhase.CRUISE


# ---------------------------------------------------------------------------
# SPEED_UNKNOWN interpolation
# ---------------------------------------------------------------------------

_MOVING_PHASES = frozenset(
    {
        DrivingPhase.ACCELERATION,
        DrivingPhase.CRUISE,
        DrivingPhase.DECELERATION,
        DrivingPhase.BRAKING,
        DrivingPhase.COAST_DOWN,
    },
)


def _interpolate_speed_unknown(phases: list[DrivingPhase]) -> None:
    """In-place interpolation of SPEED_UNKNOWN gaps.

    For each contiguous run of SPEED_UNKNOWN samples, look at the nearest
    non-SPEED_UNKNOWN neighbour on each side:
      * Both neighbours are the same moving phase → assign the gap that
        phase (a dropout inside an acceleration is still acceleration).
      * Both neighbours are different moving phases → assign the gap to
        CRUISE (we know the vehicle was moving but lack derivative info).
      * Exactly one neighbour is a moving phase (gap at run start/end) →
        assign the gap to that neighbour's phase.
      * Neither side is a moving phase (run boundary, IDLE, or another
        SPEED_UNKNOWN block) → leave as SPEED_UNKNOWN so that
        ``diagnostic_sample_mask`` still *includes* these samples
        (IDLE is excluded; SPEED_UNKNOWN is kept per issue #287).
    """
    n = len(phases)
    i = 0
    while i < n:
        if phases[i] != DrivingPhase.SPEED_UNKNOWN:
            i += 1
            continue
        # Find extent of SPEED_UNKNOWN run
        j = i
        while j < n and phases[j] == DrivingPhase.SPEED_UNKNOWN:
            j += 1
        # j is now one past the end of the gap [i, j)

        left: DrivingPhase | None = phases[i - 1] if i > 0 else None
        right: DrivingPhase | None = phases[j] if j < n else None

        left_moving = left in _MOVING_PHASES
        right_moving = right in _MOVING_PHASES

        fill: DrivingPhase | None
        if left_moving and right_moving:
            fill = left if left == right else DrivingPhase.CRUISE
        elif left_moving:
            fill = left
        elif right_moving:
            fill = right
        else:
            # Neither side is a moving phase (run boundary, IDLE, or nested
            # SPEED_UNKNOWN) — leave as SPEED_UNKNOWN.
            i = j
            continue

        if fill is None:
            i = j
            continue

        phases[i:j] = [fill] * (j - i)
        i = j


def segment_run_phases(
    samples: SampleColumns,
) -> tuple[list[DrivingPhase], list[DrivingSegment]]:
    """Classify every sample into a driving phase and return contiguous segments.

    Returns
    -------
    per_sample_phases : list[DrivingPhase]
        One phase label per sample (same order/length as *samples*).
    segments : list[DrivingSegment]
        Contiguous segments of identical phase, sorted by time.

    """
    n = len(samples)
    if n == 0:
        return [], []

    speeds = optional_floats(samples.speed_kmh)
    times = optional_floats(samples.t_s)

    series = _speed_series(times, speeds)
    slopes = speed_slopes_kmh_s(series)
    slope_at = {t_s: slope for (t_s, _speed), slope in zip(series, slopes, strict=True)}
    in_braking = TimeSpanLookup(braking_intervals(series, slopes))

    per_sample: list[DrivingPhase] = []
    for speed, t_s in zip(speeds, times, strict=True):
        slope = slope_at.get(t_s) if t_s is not None else None
        per_sample.append(classify_sample_phase(speed, slope, braking=in_braking(t_s)))

    # Fill SPEED_UNKNOWN gaps that border a moving phase (rules in
    # ``_interpolate_speed_unknown``).
    _interpolate_speed_unknown(per_sample)

    # Build contiguous segments
    segments: list[DrivingSegment] = []
    seg_start = 0
    for i in range(1, n + 1):
        if i < n and per_sample[i] == per_sample[seg_start]:
            continue
        # End of segment [seg_start, i-1]
        seg_end = i - 1
        seg_speeds = [s for s in speeds[seg_start : seg_end + 1] if s is not None]
        seg_times = [t for t in times[seg_start : seg_end + 1] if t is not None]
        # A segment without times stands at the end of the one before it.
        untimed_at = segments[-1].end_t_s if segments else None
        segments.append(
            DrivingSegment(
                phase=per_sample[seg_start],
                start_idx=seg_start,
                end_idx=seg_end,
                start_t_s=min(seg_times, default=untimed_at),
                end_t_s=max(seg_times, default=untimed_at),
                speed_min_kmh=min(seg_speeds) if seg_speeds else None,
                speed_max_kmh=max(seg_speeds) if seg_speeds else None,
                sample_count=seg_end - seg_start + 1,
            ),
        )
        seg_start = i

    return per_sample, segments


def phase_summary(segments: Sequence[DrivingSegment]) -> PhaseInfoResponse:
    """The stored summary of how much of the run each driving phase took."""
    counts: Counter[str] = Counter()
    for segment in segments:
        counts[segment.phase.value] += segment.sample_count
    total = counts.total()
    percents = {phase: count / total * 100.0 for phase, count in counts.items()}
    return {
        "phase_counts": dict(counts),
        "phase_pcts": percents,
        "total_samples": total,
        "segment_count": len(segments),
        "has_cruise": counts["cruise"] > 0,
        "has_acceleration": counts["acceleration"] > 0,
        "cruise_pct": percents.get("cruise", 0.0),
        "idle_pct": percents.get("idle", 0.0),
        "speed_unknown_pct": percents.get("speed_unknown", 0.0),
    }


def diagnostic_sample_mask(per_sample_phases: list[DrivingPhase]) -> list[bool]:
    """Return which samples are diagnostically useful: every sample except IDLE.

    IDLE samples are engine-off / stationary noise. SPEED_UNKNOWN samples are
    *included* so that GPS dropouts do not silently discard valid vibration data
    (issue #287).
    """
    return [phase is not DrivingPhase.IDLE for phase in per_sample_phases]
