"""Chart data for the PDF: amplitude against speed, and the spectrum around the reference speed."""

from __future__ import annotations

from collections import defaultdict
from math import floor
from statistics import median
from typing import TYPE_CHECKING

import numpy as np
import numpy.typing as npt

from vibesensor.analysis.diagnosis.amplitudes import LocatedSamples, tone_mg
from vibesensor.analysis.diagnosis.order_evidence import SPEED_BIN_KMH
from vibesensor.analysis.diagnosis.references import MEASURED_RPM_EXCLUDED, RunReferences
from vibesensor.common.units import SECONDS_PER_MINUTE
from vibesensor.domain.finding import Finding
from vibesensor.domain.locations import wheel_axle
from vibesensor.domain.order_reference import wheel_hz_from_speed_kmh
from vibesensor.recording.sample_columns import SampleColumns
from vibesensor.summary.diagnosis_contracts import (
    DiagnosisSpectrum,
    SpectrumPeak,
    SpeedAmplitudePoint,
)

if TYPE_CHECKING:
    from vibesensor.analysis.drive_table import DriveTable


_MIN_POINTS_PER_SPEED_BIN = 2

_SPECTRUM_HALF_WINDOW_KMH = 5.0

_SPECTRUM_MIN_WINDOW_SAMPLES = 5

_SPECTRUM_BIN_HZ = 0.5

_SPECTRUM_MAX_HZ = 200.0

_SPECTRUM_MIN_PRESENCE = 0.2

_SPECTRUM_MAX_PEAKS = 40


def amplitude_vs_speed(candidate: Finding | None, bin_hz: float) -> list[SpeedAmplitudePoint]:
    if candidate is None:
        return []
    bins: dict[tuple[str, float], list[float]] = defaultdict(list)
    for point in candidate.matched_points:
        speed = point.speed_kmh
        if speed is None or speed <= 0 or point.amp <= 0 or not point.location:
            continue
        centre = floor(speed / SPEED_BIN_KMH) * SPEED_BIN_KMH + SPEED_BIN_KMH / 2
        bins[(point.location, centre)].append(point.amp)
    return [
        {"speed_kmh": centre, "location": location, "amplitude_mg": tone_mg(median(amps), bin_hz)}
        for (location, centre), amps in sorted(bins.items(), key=lambda item: item[0])
        if len(amps) >= _MIN_POINTS_PER_SPEED_BIN
    ]


def _measured_rpm(samples: SampleColumns, rows: npt.NDArray[np.intp]) -> float | None:
    """The median measured engine RPM of the samples at *rows*."""
    measured = np.array(
        [
            source.strip().lower() not in MEASURED_RPM_EXCLUDED
            for source in samples.engine_rpm_sources
        ],
        dtype=np.bool_,
    )
    rpm = samples.engine_rpm[rows]
    # A NaN (no) RPM is not over 0.
    rpms = rpm[(rpm > 0) & measured[samples.engine_rpm_source_of[rows]]].tolist()
    return median(rpms) if rpms else None


def _order_markers(
    refs: RunReferences, speed_kmh: float, measured_rpm: float | None, location: str
) -> dict[str, float]:
    """Order frequencies at *speed_kmh* at *location*; measured RPM places the engine orders.

    A wheel sensor's wheel orders turn with the tires on its own axle.
    """
    tire = refs.tire_circumference_m
    wheel = wheel_hz_from_speed_kmh(speed_kmh, tire) if tire is not None else None
    setup = refs.tire_setup
    own_tire = setup.axle_tire_circumference_m(wheel_axle(location)) if setup is not None else tire
    own_wheel = wheel_hz_from_speed_kmh(speed_kmh, own_tire) if own_tire is not None else None
    markers: dict[str, float] = {}
    engine = measured_rpm / SECONDS_PER_MINUTE if measured_rpm is not None else None
    if own_wheel is not None:
        markers |= {"T1": own_wheel, "T2": 2 * own_wheel}
    if wheel is not None and refs.final_drive_ratio is not None:
        shaft = wheel * refs.final_drive_ratio
        markers |= {"P1": shaft, "P2": 2 * shaft}
        if engine is None and refs.gear_ratio is not None:
            engine = shaft * refs.gear_ratio
    # An EV's motor is the driveshaft order (P1/P2); it has no engine orders.
    if engine is not None:
        markers |= {order.code: order.multiple * engine for order in refs.engine_orders}
    return markers


def spectrum_chart(
    located: LocatedSamples,
    table: DriveTable,
    bin_hz: float,
    *,
    location: str | None,
    centre_speed_kmh: float | None,
    refs: RunReferences,
) -> DiagnosisSpectrum | None:
    if location is None:
        return None
    # Moving samples only: standing still is no point on the speed axis.
    at_location = located.rows_at(location)
    # A NaN (no) speed is not over 0.
    moving = at_location[located.samples.speed_kmh[at_location] > 0]
    if not moving.size:
        return None
    moving_speeds = located.samples.speed_kmh[moving]
    centre = centre_speed_kmh if centre_speed_kmh is not None else median(moving_speeds.tolist())
    near = np.abs(moving_speeds - centre) <= _SPECTRUM_HALF_WINDOW_KMH
    rows, window_speeds_array = (
        (moving[near], moving_speeds[near])
        if np.count_nonzero(near) >= _SPECTRUM_MIN_WINDOW_SAMPLES
        else (moving, moving_speeds)
    )
    window_speeds: list[float] = window_speeds_array.tolist()
    bins: dict[float, list[float]] = defaultdict(list)
    starts = table.peak_start
    for row in rows.tolist():
        start, end = int(starts[row]), int(starts[row + 1])
        seen: dict[float, float] = {}
        for hz, amp in zip(
            table.peak_hz[start:end].tolist(), table.peak_amp[start:end].tolist(), strict=True
        ):
            if hz > _SPECTRUM_MAX_HZ:
                continue
            key = floor(hz / _SPECTRUM_BIN_HZ) * _SPECTRUM_BIN_HZ + _SPECTRUM_BIN_HZ / 2
            seen[key] = max(amp, seen.get(key, 0.0))
        for key, amp in seen.items():
            bins[key].append(amp)
    min_count = max(1, int(rows.size * _SPECTRUM_MIN_PRESENCE))
    recurring = [(hz, median(amps)) for hz, amps in bins.items() if len(amps) >= min_count]
    recurring.sort(key=lambda item: -item[1])
    peaks: list[SpectrumPeak] = [
        {"hz": hz, "amplitude_mg": tone_mg(amp, bin_hz)}
        for hz, amp in sorted(recurring[:_SPECTRUM_MAX_PEAKS])
    ]
    floors = table.floor_amp_g[rows][table.has_floor[rows]].tolist()
    window_centre = median(window_speeds)
    return {
        "location": location,
        "speed_min_kmh": min(window_speeds),
        "speed_max_kmh": max(window_speeds),
        "floor_mg": tone_mg(median(floors), bin_hz) if floors else None,
        "peaks": peaks,
        "order_markers": _order_markers(
            refs, window_centre, _measured_rpm(located.samples, rows), location
        ),
    }
