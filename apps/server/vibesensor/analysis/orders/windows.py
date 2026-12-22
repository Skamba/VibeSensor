"""What every order hypothesis reads of a drive, and the windows one could be heard in."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from vibesensor.analysis.drive_table import DriveTable
from vibesensor.analysis.orders.tracking import (
    speed_rates_kmh_per_s,
)
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.dsp.constants import FFT_N, SAMPLE_RATE_HZ
from vibesensor.dsp.window_spectrum import (
    SpectraByRows,
    spectra_by_rows,
)
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sample_columns import coded, first_seen, optional_floats

BRAKING_PHASE = DrivingPhase.BRAKING.value
GUIDED_COAST_PHASE = "guided_coast_down"
# The cells of the rest of the drive.
DRIVING_PHASE = ""
ACCELERATION_PHASE = DrivingPhase.ACCELERATION.value


def window_duration_s(context: RunMetadata) -> float:
    """The length of the run's analysis windows."""
    sample_rate_hz = context.raw_sample_rate_hz or SAMPLE_RATE_HZ
    return (context.fft_window_size_samples or FFT_N) / sample_rate_hz


def names_in(names: Sequence[str | None], wanted: Collection[str]) -> npt.NDArray[np.bool_]:
    """Whether each of *names* is one of *wanted*: a mask to index with codes into *names*."""
    return np.array([name in wanted for name in names], dtype=np.bool_)


@dataclass(frozen=True, slots=True)
class PeakTable:
    """A drive's ranked peaks by sample, as rows padded with infinite frequencies.

    Built once per drive, so each hypothesis finds every sample's nearest
    peak in one array operation rather than one sample at a time.
    """

    hz: npt.NDArray[np.float64]
    amp: npt.NDArray[np.float64]
    # Whether each sample has a peak.
    any: npt.NDArray[np.bool_]


def peak_table(table: DriveTable, kept: npt.NDArray[np.bool_]) -> PeakTable:
    """The drive's analysed peaks *kept*, a row per sample in rank order, padded with infinities.

    Padded to the most peaks any sample keeps.
    """
    rows = table.peak_row[kept]
    counts = np.bincount(rows, minlength=table.size)
    width = max(1, int(counts.max(initial=0)))
    column = np.arange(rows.size) - (np.cumsum(counts) - counts)[rows]
    hz = np.full((table.size, width), np.inf)
    amp = np.zeros((table.size, width))
    hz[rows, column] = table.peak_hz[kept]
    amp[rows, column] = table.peak_amp[kept]
    return PeakTable(hz, amp, counts > 0)


@dataclass(frozen=True, slots=True)
class DriveFacts:
    """What every hypothesis reads of a drive's samples the same way, as columns.

    Worked out once per drive (``drive_facts``): every hypothesis reads them
    the same way.
    """

    # The length of an analysis window, and the width of its spectrum's bins.
    window_s: float
    bin_hz: float
    # Each sample's location, speed bin (``None`` where it is not moving) and
    # phase label, as an index into the drive's own (``locations``,
    # ``speed_bins``, ``phases``, each in the order they first come), and its
    # floor (0 where it has none).
    location_of: npt.NDArray[np.intp]
    locations: Sequence[str]
    speed_bin_of: npt.NDArray[np.intp]
    speed_bins: Sequence[str | None]
    phase_of: npt.NDArray[np.intp]
    phases: Sequence[str | None]
    floor: npt.NDArray[np.float64]
    # The cell each sample's line read is filed in, its sensor, speed bin and
    # the driving phase it is grouped by (``_cell_phases``): the drive's cells,
    # in the order they first come, and each sample's among them.
    cells: Sequence[tuple[str, str, str]]
    cell_of: npt.NDArray[np.intp]
    # Each sample's speed (0 where unknown) and its rate of change (km/h per s).
    speed_kmh: npt.NDArray[np.float64]
    speed_rate: npt.NDArray[np.float64]
    # Whether the sample has a spectrum the replay rebuilt, and the spectra.
    spectral: npt.NDArray[np.bool_]
    spectra: SpectraByRows
    # Each sample's time (NaN where unknown).
    t_s: npt.NDArray[np.float64]
    # Each sample's speed as recorded (NaN where it has none), and its time
    # and speed as values (None where none), which a finding's matches share.
    recorded_speed_kmh: npt.NDArray[np.float64]
    sample_t_s: Sequence[float | None]
    sample_speed_kmh: Sequence[float | None]


def drive_facts(
    table: DriveTable,
    context: RunMetadata,
    per_sample_phases: Sequence[DrivingPhase],
) -> DriveFacts:
    """The drive's ``DriveFacts``."""
    phase_of, phases = coded([phase.value for phase in per_sample_phases])
    # Not moving (``None``) comes where it first comes, like any speed bin.
    speed_bin_of, speed_bins = first_seen(
        np.where(table.speed_bin_of >= 0, table.speed_bin_of, len(table.speed_bins)),
        [*table.speed_bins, None],
    )
    cell_phase_of, cell_phases = _cell_phases(table, context, phase_of, phases)
    cell_key = (table.location_of * (len(speed_bins) + 1) + speed_bin_of) * len(
        cell_phases
    ) + cell_phase_of
    keys, first, key_of = np.unique(cell_key, return_index=True, return_inverse=True)
    ordered = np.argsort(first, kind="stable")
    cell_number = np.empty(keys.size, dtype=np.intp)
    cell_number[ordered] = np.arange(keys.size)
    speed = table.speed_kmh
    sample_rate_hz = context.raw_sample_rate_hz or SAMPLE_RATE_HZ
    return DriveFacts(
        window_s=window_duration_s(context),
        bin_hz=sample_rate_hz / (context.fft_window_size_samples or FFT_N),
        location_of=table.location_of,
        locations=table.locations,
        speed_bin_of=speed_bin_of,
        speed_bins=speed_bins,
        phase_of=phase_of,
        phases=phases,
        floor=table.floor_or_zero,
        cells=[
            (
                table.locations[table.location_of[row]],
                speed_bins[speed_bin_of[row]] or "",
                cell_phases[cell_phase_of[row]],
            )
            for row in first[ordered].tolist()
        ],
        cell_of=cell_number[key_of.reshape(-1)],
        # A speed of 0 or none is 0.
        speed_kmh=np.where(table.has_speed & (speed != 0), speed, 0.0),
        speed_rate=speed_rates_kmh_per_s(table),
        spectral=np.array([spectrum is not None for spectrum in table.spectra], dtype=np.bool_),
        spectra=spectra_by_rows(table.spectra),
        t_s=table.t_s,
        recorded_speed_kmh=speed,
        sample_t_s=optional_floats(table.t_s),
        sample_speed_kmh=optional_floats(speed),
    )


def _cell_phases(
    table: DriveTable,
    context: RunMetadata,
    phase_of: npt.NDArray[np.intp],
    phases: Sequence[str | None],
) -> tuple[npt.NDArray[np.intp], tuple[str, str, str]]:
    """The driving phase each sample's read is grouped by, as an index into the three.

    Braking, or the rest of the drive (``_drive_phase``). The guided test's
    coast-down in neutral is its own: the engine drops to idle there while
    the road speed carries on, which is how the test tells an engine order
    from a road-speed one at the same line.
    """
    braking = np.array([phase == BRAKING_PHASE for phase in phases], dtype=np.bool_)
    cell_phase_of = braking[phase_of].astype(np.intp)
    for step in context.guided_phases:
        if step.phase == "coast_down":
            end_t_s = step.end_t_s if step.end_t_s is not None else float("inf")
            cell_phase_of[table.timed & (step.start_t_s <= table.t_s) & (table.t_s < end_t_s)] = 2
    return cell_phase_of, (DRIVING_PHASE, BRAKING_PHASE, GUIDED_COAST_PHASE)


@dataclass(frozen=True, slots=True)
class HypothesisWindows:
    """The spectra one hypothesis could be heard in, as columns, with each one's ranked-peak match.

    Columns, not an object per window: each hypothesis looks at every window.
    *location* and *phase* index ``DriveFacts.locations`` and ``DriveFacts.phases``.
    """

    sample: npt.NDArray[np.intp]
    predicted_hz: npt.NDArray[np.float64]
    location: npt.NDArray[np.intp]
    speed_bin: npt.NDArray[np.intp]
    phase: npt.NDArray[np.intp]
    floor: npt.NDArray[np.float64]
    # Whether a ranked peak matches the order, the nearest peak's frequency,
    # amplitude and relative error, and whether the match is clear of the floor.
    matched: npt.NDArray[np.bool_]
    matched_hz: npt.NDArray[np.float64]
    amp: npt.NDArray[np.float64]
    rel_error: npt.NDArray[np.float64]
    clear: npt.NDArray[np.bool_]
