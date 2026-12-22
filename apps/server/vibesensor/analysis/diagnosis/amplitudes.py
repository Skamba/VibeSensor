"""Per-location amplitudes of the diagnosed order (or overall), their floors and ratios."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from math import isnan
from statistics import median
from typing import TYPE_CHECKING

import numpy as np
import numpy.typing as npt

from vibesensor.analysis.location_analysis import NEAR_TIE_DOMINANCE_THRESHOLD
from vibesensor.analysis.phase_segmentation import TimeSpanLookup
from vibesensor.common.units import G_TO_MG
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.dsp.strength_bands import BANDS
from vibesensor.dsp.vibration_strength import percentile, vibration_strength_db_scalar
from vibesensor.dsp.window_spectrum import tone_line_level_g
from vibesensor.recording.sample_columns import SampleColumns, optional_floats, rows_of_groups
from vibesensor.summary.diagnosis_contracts import (
    AmplitudeBasis,
    LocationAmplitudeRow,
    UnexplainedVibration,
)

if TYPE_CHECKING:
    from vibesensor.analysis.drive_table import DriveTable


# The first location leads the next by this amplitude ratio: "stronger at", not "similar".
_DOMINANT_RATIO = 1.5

# With no cause found, the run still felt a vibration when a sensor's peaks
# (p95) stand out of the spectrum around them by the elevated strength band
# (L3, 26 dB). The p95 of every window's most prominent peak sits about 10 dB
# over its local floor on a smooth road and in the moderate band (16-26 dB)
# with a healthy car's residual wheel imbalance; a body resonance or an
# unchecked motor order is well above. The road's broad wheel-hop hump at a
# wheel sensor is its own background, however far above the band's overall floor.
_UNEXPLAINED_MIN_DB = next(band["min_db"] for band in BANDS if band["key"] == "l3")


@dataclass(frozen=True, slots=True)
class LocatedSamples:
    """The drive's samples, each with its location label (``location_labels``)."""

    samples: SampleColumns
    label_of: npt.NDArray[np.intp]
    labels: list[str]

    def locations(self) -> list[str]:
        """Each sample's location label."""
        return [self.labels[code] for code in self.label_of.tolist()]

    def rows_at(self, location: str) -> npt.NDArray[np.intp]:
        """The samples at *location*."""
        if location not in self.labels:
            return np.empty(0, dtype=np.intp)
        return np.flatnonzero(self.label_of == self.labels.index(location))


def to_mg(amp_g: float) -> float:
    return amp_g * G_TO_MG


def tone_mg(level_g: float, bin_hz: float) -> float:
    """A level read on the combined spectrum as the peak of a steady tone, in mg.

    The scale workshop limits and vibration analysers read (``docs/metrics.md``,
    "Diagnosis amplitude (mg)"): the three axes' peaks as a vector. *bin_hz*:
    the spectrum's bin width the level was read at.
    """
    return to_mg(level_g / tone_line_level_g(1.0, bin_hz))


def location_floors(located: LocatedSamples, table: DriveTable) -> dict[str, float]:
    """Each location's median sample floor (``DriveTable.floor_amp_g``)."""
    floors: dict[str, list[float]] = defaultdict(list)
    for location, has_floor, floor_amp in zip(
        located.locations(), table.has_floor.tolist(), table.floor_amp_g.tolist(), strict=True
    ):
        if has_floor:
            floors[location].append(floor_amp)
    return {location: median(values) for location, values in floors.items() if values}


def _with_ratios(
    amplitudes: dict[str, float | None],
    *,
    floors: dict[str, float],
    presence: dict[str, float | None],
    bin_hz: float,
) -> list[LocationAmplitudeRow]:
    strongest = max((amp for amp in amplitudes.values() if amp is not None), default=None)
    rows: list[LocationAmplitudeRow] = []
    for location, amp in amplitudes.items():
        floor_amp = floors.get(location)
        rows.append(
            {
                "location": location,
                "amplitude_mg": tone_mg(amp, bin_hz) if amp is not None else None,
                "db_above_floor": (
                    vibration_strength_db_scalar(peak_band_rms_amp_g=amp, floor_amp_g=floor_amp)
                    if amp is not None and floor_amp is not None
                    else None
                ),
                "ratio_to_strongest": (amp / strongest if amp is not None and strongest else None),
                "presence_ratio": presence.get(location),
            }
        )
    rows.sort(key=lambda row: -(row["amplitude_mg"] or -1.0))
    return rows


def _order_location_amplitudes(
    candidate: Finding,
    located: LocatedSamples,
    floors: dict[str, float],
    braking: Sequence[tuple[float, float]],
    bin_hz: float,
) -> list[LocationAmplitudeRow]:
    amps: dict[str, list[float]] = defaultdict(list)
    heard: Counter[str] = Counter()
    for point in candidate.matched_points:
        if point.amp > 0 and point.location:
            amps[point.location].append(point.amp)
            heard[point.location] += point.heard
    brakes = candidate.suspected_source is VibrationSource.BRAKES
    in_braking = TimeSpanLookup(braking) if brakes else None
    samples = located.samples
    # A NaN (no) speed is not over 0.
    moving = np.flatnonzero(samples.speed_kmh > 0).tolist()
    if in_braking is not None:
        times = optional_floats(samples.t_s)
        moving = [row for row in moving if in_braking(times[row])]
    labels = located.locations()
    speed_samples: Counter[str] = Counter(labels[row] for row in moving)
    locations = sorted(set(located.labels) | set(amps))
    # The order's own level read at its line at every sensor (``sensor_levels``),
    # comparable between sensors whatever road noise each one carries. Where a
    # sensor that matched the order has no reads (its spectra were not rebuilt),
    # or the reads place the order over the floor at no sensor, the peaks it
    # matched are all there is to compare: the median of those at each sensor.
    levels = {level.location: level for level in candidate.sensor_levels}
    if set(amps) - set(levels) or not any(level.level_g > 0 for level in levels.values()):
        levels = {}
    medians: dict[str, float | None] = {
        location: (
            levels[location].level_g
            if location in levels
            else median(amps[location])
            if amps.get(location) and not levels
            else None
        )
        for location in locations
    }
    presence: dict[str, float | None] = {
        location: (
            min(1.0, heard[location] / speed_samples[location]) if speed_samples[location] else None
        )
        for location in locations
    }
    return _with_ratios(medians, floors=floors, presence=presence, bin_hz=bin_hz)


def _overall_location_amplitudes(
    located: LocatedSamples,
    floors: dict[str, float],
    bin_hz: float,
) -> list[LocationAmplitudeRow]:
    peaks: dict[str, list[float]] = {}
    peak_amps = located.samples.strength_peak_amp_g
    for location, rows in zip(
        located.labels, rows_of_groups(located.label_of, len(located.labels)), strict=True
    ):
        amps = peak_amps[rows]
        # A NaN (no) amplitude is not over 0.
        peaks[location] = amps[amps > 0].tolist()
    locations = sorted(located.labels)
    p95: dict[str, float | None] = {
        location: percentile(sorted(peaks[location]), 0.95) if peaks.get(location) else None
        for location in locations
    }
    return _with_ratios(p95, floors=floors, presence=dict.fromkeys(locations), bin_hz=bin_hz)


def unexplained_vibration(
    located: LocatedSamples, table: DriveTable, bin_hz: float
) -> UnexplainedVibration | None:
    """The vibration a sensor felt by the elevated band (L3) or above, where it stood out most.

    Each spectrum counts its peak that stands out most from its local floor:
    a tone, not the broad hump the road rings at a wheel sensor's wheel hop.
    A sensor felt a vibration where those peaks' prominence (p95) reaches the
    elevated band; the one where it stands out most is named, at the level
    (p95) of those peaks there. Not the location's strongest peak at any
    frequency: at a wheel that is mostly the wheel hop every car has.
    """
    prominent: dict[str, list[tuple[float, float]]] = defaultdict(list)
    starts = table.peak_start.tolist()
    amps = table.peak_amp.tolist()
    local_floors = table.peak_local_floor_amp_g.tolist()
    for row, (location, strength_floor) in enumerate(
        zip(
            located.locations(),
            optional_floats(located.samples.strength_floor_amp_g),
            strict=True,
        )
    ):
        peak = _most_prominent_peak(
            amps[starts[row] : starts[row + 1]],
            local_floors[starts[row] : starts[row + 1]],
            strength_floor or 0.0,
        )
        if peak is not None:
            prominent[location].append(peak)
    felt = [
        (prominence, location)
        for location, peaks in prominent.items()
        for prominence in (percentile(sorted(db for db, _amp in peaks), 0.95),)
        if prominence >= _UNEXPLAINED_MIN_DB
    ]
    if not felt:
        return None
    _prominence, location = max(felt, key=lambda found: (found[0], found[1]))
    amp = percentile(sorted(amp for _db, amp in prominent[location]), 0.95)
    return {"location": location, "amplitude_mg": tone_mg(amp, bin_hz)}


def _most_prominent_peak(
    amps: Sequence[float], local_floors: Sequence[float], overall_floor: float
) -> tuple[float, float] | None:
    """How far a sample's peak that stands out most does (dB), and its amplitude.

    A peak recorded without its local floor (NaN) stands on the sample's
    overall floor. The first of equally prominent peaks counts.
    """
    prominent: tuple[float, float] | None = None
    for amp, local_floor in zip(amps, local_floors, strict=True):
        prominence = vibration_strength_db_scalar(
            peak_band_rms_amp_g=amp,
            floor_amp_g=overall_floor if isnan(local_floor) else local_floor,
        )
        if prominent is None or prominence > prominent[0]:
            prominent = (prominence, amp)
    return prominent


def location_amplitudes(
    candidate: Finding | None,
    located: LocatedSamples,
    floors: dict[str, float],
    braking: Sequence[tuple[float, float]],
    bin_hz: float,
) -> tuple[list[LocationAmplitudeRow], AmplitudeBasis]:
    """Per-location amplitudes at the candidate's order, or overall without one."""
    if candidate is not None and candidate.matched_points:
        return _order_location_amplitudes(candidate, located, floors, braking, bin_hz), "order"
    return _overall_location_amplitudes(located, floors, bin_hz), "overall"


def location_first_on_a_tie(
    rows: list[LocationAmplitudeRow], location: str | None
) -> list[LocationAmplitudeRow]:
    """*rows* with the diagnosis's location first when it ties the strongest.

    Location scoring calls two locations within ``NEAR_TIE_DOMINANCE_THRESHOLD``
    of each other a tie and names its own winner; within that margin the rows
    follow it, so the table, the car diagram and the findings name one location.
    """
    index = next(
        (
            index
            for index, row in enumerate(rows)
            if row["location"] == location and row["amplitude_mg"]
        ),
        None,
    )
    if not index or rows[0]["amplitude_mg"] is None:
        return rows
    amplitude = rows[index]["amplitude_mg"] or 0.0
    if rows[0]["amplitude_mg"] >= amplitude * NEAR_TIE_DOMINANCE_THRESHOLD:
        return rows
    return [rows[index], *rows[:index], *rows[index + 1 :]]


def location_dominant(rows: Sequence[LocationAmplitudeRow]) -> bool:
    """Whether the first location's amplitude clearly leads the next one's.

    Only when the next location has the order over its floor too (a ratio to
    compare); the first may be a little weaker when it leads a near tie.
    """
    top = [row for row in rows if row["amplitude_mg"] is not None][:2]
    if len(top) != 2 or not top[1]["ratio_to_strongest"]:
        return False
    return (top[0]["amplitude_mg"] or 0.0) / (top[1]["amplitude_mg"] or 1.0) >= _DOMINANT_RATIO


def strongest_row_location(rows: Sequence[LocationAmplitudeRow]) -> str | None:
    return rows[0]["location"] if rows and rows[0]["amplitude_mg"] is not None else None
