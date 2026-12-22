"""A drive's ranked peaks, gathered by frequency bin."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from vibesensor.analysis.drive_table import DriveTable, counts_by_group, groups_in_order
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.recording.sample_columns import coded

FREQ_BIN_HZ = 2.0


@dataclass(frozen=True, slots=True)
class PeakBin:
    """The peaks of one frequency bin, in the drive's order, and where they were."""

    center_hz: float
    amps: Sequence[float]
    # Each peak's window floor, 0 where it has none.
    floors: Sequence[float]
    # Of the peaks while the car was moving.
    speed_amp_pairs: Sequence[tuple[float, float]]
    # How many of the peaks came from each sensor, speed bin and driving phase.
    location_counts: Mapping[str, int]
    speed_bin_counts: Mapping[str, int]
    phase_counts: Mapping[str, int]


def peak_bins(table: DriveTable, per_sample_phases: Sequence[DrivingPhase]) -> list[PeakBin]:
    """The drive's analysed peaks by frequency bin, the bins as its peaks first fall in them."""
    row = table.peak_row
    centre = np.floor(table.peak_hz / FREQ_BIN_HZ) * FREQ_BIN_HZ + FREQ_BIN_HZ * 0.5
    bins, bin_of = groups_in_order(centre)
    # The peaks bin by bin, each bin's in the drive's order.
    order = np.argsort(bin_of, kind="stable")
    bounds = np.searchsorted(bin_of[order], np.arange(len(bins) + 1)).tolist()
    ordered_row = row[order]
    amps = table.peak_amp[order].tolist()
    floors = table.floor_or_zero[ordered_row].tolist()
    peak_moving = table.moving[ordered_row]
    moving_bounds = np.concatenate(([0], np.cumsum(peak_moving)))[bounds].tolist()
    speed_amp_pairs = list(
        zip(
            table.speed_kmh[ordered_row][peak_moving].tolist(),
            table.peak_amp[order][peak_moving].tolist(),
            strict=True,
        )
    )
    ordered_bin = bin_of[order]
    location_counts_by_bin = counts_by_group(
        ordered_bin,
        table.location_of[ordered_row],
        table.located[table.location_of[ordered_row]],
        table.locations,
    )
    speed_bin_of = table.speed_bin_of[ordered_row]
    speed_bin_counts_by_bin = counts_by_group(
        ordered_bin, speed_bin_of, speed_bin_of >= 0, table.speed_bins
    )
    phase_of, phases = coded([phase.value for phase in per_sample_phases])
    phase_counts_by_bin = counts_by_group(
        ordered_bin, phase_of[ordered_row], np.ones(row.size, dtype=np.bool_), phases
    )
    result: list[PeakBin] = []
    for number, center_hz in enumerate(bins):
        start, end = bounds[number], bounds[number + 1]
        result.append(
            PeakBin(
                center_hz=center_hz,
                amps=amps[start:end],
                floors=floors[start:end],
                speed_amp_pairs=speed_amp_pairs[moving_bounds[number] : moving_bounds[number + 1]],
                location_counts=location_counts_by_bin.get(number, {}),
                speed_bin_counts=speed_bin_counts_by_bin.get(number, {}),
                phase_counts=phase_counts_by_bin.get(number, {}),
            )
        )
    return result
