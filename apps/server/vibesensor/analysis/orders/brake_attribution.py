"""Brake judder: a wheel order that is there while the car brakes, and only then.

A brake disc with thickness variation or runout pulses the brake torque once
(sometimes twice) per wheel turn, so it shakes the car at the wheel's own order,
but only with the brakes on. An unbalanced or out-of-round wheel shakes at the
same order whether or not the car brakes. A wheel order is put down to the
brakes when, at the sensors that hear it, it is there in most braking spectra
and, at the same speeds, practically never while the car is not braking.

Each spectrum spans a few seconds (2.56 s at 800 Hz), so the spectra that
straddle the start or end of a braking spell show it partly; they count for
neither side. See "Brake judder" in ``docs/analysis_pipeline.md``.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from math import isnan
from statistics import median
from typing import NamedTuple

from vibesensor.analysis.orders.match_accumulator import OrderMatchAccumulator
from vibesensor.analysis.orders.windows import BRAKING_PHASE
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.domain.order_match import SensorOrderLevel
from vibesensor.recording.sample_columns import SampleColumns, optional_floats

__all__ = ["as_brake_finding", "only_while_braking"]

# Enough braking spectra at the sensors that hear the order to judge it: about
# two seconds of braking per sensor at the 4 Hz spectrum rate (and as many
# spectra while not braking).
_MIN_SPECTRA = 8
# The order is in at least half of the braking spectra of the stops it shows
# in. A stop shows it when it is in at least a quarter of that stop's spectra
# within 12 dB (a quarter of the amplitude) of the loudest stop's level: road
# noise lands a floor-level peak near the predicted frequency in about a third
# of the spectra. A stop that does not show it may have been an EV's or PHEV's
# regeneration alone, without touching the discs, or judder may need hot discs.
_MIN_BRAKING_HEARD_SHARE = 0.5
_MIN_STOP_HEARD_SHARE = 0.25
_PRESENT_LEVEL_RATIO = 0.25
# ...and in at most one in ten of the other spectra at the same speeds, counting
# only peaks within 12 dB of its braking level at the same sensor, at the
# sensors that hear it while braking.
_MAX_CLEAR_PRESENT_SHARE = 0.1
# Half a spectrum's span when the sample does not carry its analysis window.
_DEFAULT_HALF_WINDOW_S = 1.28
# Braking samples further apart than this belong to different stops.
_STOP_GAP_S = 1.0


class _Heard(NamedTuple):
    """A heard match: its sample, amplitude, speed (NaN where none) and sensor."""

    idx: int
    amp: float
    speed_kmh: float
    location: str


def _half_window_s(start_us: float, end_us: float) -> float:
    # A NaN (no) window start or end is not before the other.
    if not start_us < end_us:
        return _DEFAULT_HALF_WINDOW_S
    return (end_us - start_us) / 2e6


def _near(times: Sequence[float], t_s: float, distance_s: float) -> bool:
    idx = bisect_left(times, t_s)
    neighbours = times[max(0, idx - 1) : idx + 1]
    return any(abs(t - t_s) <= distance_s for t in neighbours)


def _braking_stops(times: Sequence[float | None], braking: Sequence[bool]) -> dict[int, int]:
    """The stop (numbered in time order) each timed braking sample belongs to."""
    timed = sorted(
        (t_s, idx)
        for idx, (t_s, is_braking) in enumerate(zip(times, braking, strict=True))
        if is_braking and t_s is not None
    )
    stop_of: dict[int, int] = {}
    stop = 0
    for position, (t_s, idx) in enumerate(timed):
        if position and t_s - timed[position - 1][0] > _STOP_GAP_S:
            stop += 1
        stop_of[idx] = stop
    return stop_of


def only_while_braking(
    match: OrderMatchAccumulator,
    samples: SampleColumns,
    per_sample_phases: Sequence[DrivingPhase],
) -> bool:
    """Whether the matched order is there while braking and not otherwise."""
    times = optional_floats(samples.t_s)
    stop_of_sample = _braking_stops(
        times, [phase is DrivingPhase.BRAKING for phase in per_sample_phases]
    )
    names = match.matches.locations
    location_of = {
        idx: names[code]
        for idx, code in zip(
            match.possible_sample.tolist(), match.possible_location.tolist(), strict=True
        )
        if not match.heard_locations or names[code] in match.heard_locations
    }
    stop_of = {idx: stop_of_sample[idx] for idx in location_of if idx in stop_of_sample}
    matches = match.matches.take(match.matches.heard)
    heard = [
        _Heard(*row)
        for row in zip(
            matches.sample.tolist(),
            matches.amp.tolist(),
            matches.speed_kmh.tolist(),
            matches.location_names(),
            strict=True,
        )
    ]
    judder = _heard_in_stops([point for point in heard if point.idx in stop_of], stop_of)
    if not judder:
        return False
    braking_times = sorted(t_s for idx in stop_of_sample if (t_s := times[idx]) is not None)
    clear_location_of = {
        idx: location
        for idx, location in location_of.items()
        if idx not in stop_of and _clear_of_braking(samples, idx, times[idx], braking_times)
    }
    return _gone_without_braking(judder, heard, clear_location_of, samples)


def _clear_of_braking(
    samples: SampleColumns, idx: int, t_s: float | None, braking_times: Sequence[float]
) -> bool:
    """Whether no braking falls in the spectrum of the not-braking sample *idx*."""
    if t_s is None:
        return False
    half_window_s = _half_window_s(
        float(samples.analysis_window_start_us[idx]), float(samples.analysis_window_end_us[idx])
    )
    return not _near(braking_times, t_s, half_window_s)


def _heard_in_stops(points: Sequence[_Heard], stop_of: Mapping[int, int]) -> list[_Heard]:
    """The braking *points* of the stops that show the order; none when it is seldom heard there.

    *stop_of* holds every braking spectrum the order could be heard in.
    """
    spectra_in = Counter(stop_of.values())
    amps_in: dict[int, list[float]] = {}
    for point in points:
        amps_in.setdefault(stop_of[point.idx], []).append(point.amp)
    # The loudest stop's level, among the stops heard often enough to judge.
    loudest = max(
        (
            median(amps)
            for stop, amps in amps_in.items()
            if len(amps) >= _MIN_STOP_HEARD_SHARE * spectra_in[stop]
        ),
        default=None,
    )
    if loudest is None:
        return []
    shown = {
        stop
        for stop, amps in amps_in.items()
        if sum(amp >= _PRESENT_LEVEL_RATIO * loudest for amp in amps)
        >= _MIN_STOP_HEARD_SHARE * spectra_in[stop]
    }
    spectra = sum(spectra_in[stop] for stop in shown)
    heard = [point for point in points if stop_of[point.idx] in shown]
    if spectra < _MIN_SPECTRA or len(heard) < _MIN_BRAKING_HEARD_SHARE * spectra:
        return []
    return heard


def _gone_without_braking(
    judder: Sequence[_Heard],
    heard: Sequence[_Heard],
    clear_location_of: Mapping[int, str],
    samples: SampleColumns,
) -> bool:
    """Whether the spectra clear of braking, at the speeds braked through, lack the order.

    Each sensor is held against its own braking level: one that hears the order
    faintly throughout (an imbalance across the axle) would otherwise count as
    the order gone while not braking, beside the loud one that heard it.
    """
    # A NaN (no) speed is in no band.
    speeds = [point.speed_kmh for point in judder if not isnan(point.speed_kmh)]
    if not speeds:
        return False
    low, high = min(speeds), max(speeds)
    amps_at: dict[str, list[float]] = {}
    for point in judder:
        amps_at.setdefault(point.location, []).append(point.amp)
    level_at = {location: median(amps) for location, amps in amps_at.items()}
    spectra = sum(
        location in level_at and low <= float(samples.speed_kmh[idx]) <= high
        for idx, location in clear_location_of.items()
    )
    present = sum(
        point.idx in clear_location_of
        and point.location in level_at
        and low <= point.speed_kmh <= high
        and point.amp >= _PRESENT_LEVEL_RATIO * level_at[point.location]
        for point in heard
    )
    return spectra >= _MIN_SPECTRA and present <= _MAX_CLEAR_PRESENT_SHARE * spectra


def as_brake_finding(finding: Finding, braking_levels: tuple[SensorOrderLevel, ...]) -> Finding:
    """The wheel-order *finding* put down to the brakes: its judder while braking.

    *braking_levels* are the order's levels at each sensor read over the
    braking windows only (``OrderMatchAccumulator.braking_sensor_levels``).
    """
    return replace(
        finding,
        suspected_source=VibrationSource.BRAKES,
        dominant_phase=BRAKING_PHASE,
        phases_detected=(BRAKING_PHASE,),
        # The judder is what the order did while braking; its other matches are
        # road noise that lands near the predicted frequency.
        matched_points=tuple(
            point for point in finding.matched_points if point.phase == BRAKING_PHASE
        ),
        sensor_levels=braking_levels,
    )
