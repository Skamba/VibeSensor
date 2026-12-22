"""An order's spectral line: where it lies, the peaks off it, and every window's read at it.

An order is a line at one constant factor times its predicted frequency; road
noise lands anywhere near it. See "Order-tracked reads" in ``docs/order_tracking.md``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

from vibesensor.analysis.constants import (
    MIN_ANALYSIS_FREQ_HZ,
    ORDER_LINE_MIN_POINTS,
    ORDER_LINE_MIN_SHARE,
    ORDER_LINE_MIN_TOLERANCE_WIDTHS,
    ORDER_LINE_WIDTH_MIN_BINS,
    ORDER_LINE_WIDTH_REL,
)
from vibesensor.analysis.orders.match_accumulator import NO_WINDOWS
from vibesensor.analysis.orders.tracking import (
    CellKey,
    CellReads,
    TrackedCells,
)
from vibesensor.analysis.orders.windows import (
    ACCELERATION_PHASE,
    BRAKING_PHASE,
    DriveFacts,
    HypothesisWindows,
    names_in,
)
from vibesensor.dsp.constants import FFT_N, SAMPLE_RATE_HZ
from vibesensor.dsp.fixed_tones import RingingTone
from vibesensor.dsp.line_significance import CONTROL_REACHES
from vibesensor.dsp.order_bands import order_peak_tolerances_hz
from vibesensor.dsp.window_spectrum import (
    line_reach_hz,
    line_reads,
)
from vibesensor.recording.run_schema import RunMetadata

_NO_READS = CellReads(NO_WINDOWS, np.empty(0), np.empty(0), np.empty(0))


def fft_bin_hz(context: RunMetadata) -> float:
    sample_rate_hz = context.raw_sample_rate_hz or SAMPLE_RATE_HZ
    fft_n = context.fft_window_size_samples or FFT_N
    return sample_rate_hz / fft_n


def line_width_hz(hz: npt.NDArray[np.float64], bin_hz: float) -> npt.NDArray[np.float64]:
    """Half a peak's width on the order's line at each frequency *hz*."""
    return np.maximum(ORDER_LINE_WIDTH_REL * hz, ORDER_LINE_WIDTH_MIN_BINS * bin_hz)


def is_harmonic_of(
    peak_hz: npt.NDArray[np.float64],
    fundamental_hz: npt.NDArray[np.float64],
    multiple: int,
    bin_hz: float,
) -> npt.NDArray[np.bool_]:
    """Whether each peak is the *multiple*-th harmonic of its fundamental's in the same spectrum.

    Read off one spectrum, the two differ from an exact harmonic only by where
    each sits on its line: the fundamental's error *multiple* times over plus
    the harmonic's own (``line_width_hz``).
    """
    tolerance_hz = (multiple + 1) * line_width_hz(fundamental_hz, bin_hz)
    return np.abs(peak_hz - multiple * fundamental_hz) <= tolerance_hz


def off_line_windows(
    windows: HypothesisWindows, drive: DriveFacts, bin_hz: float, compliance: float
) -> npt.NDArray[np.bool_]:
    """The windows whose clear match is off the order's line (see ``_off_the_line``).

    Groups are per sensor and split by braking: a
    brake order is a line only while braking, and firm braking smears every
    line. The sensors with too few clear matches to judge on their own are
    judged together: an order's line is at the same frequency at every sensor.
    """
    masked = np.zeros(windows.sample.size, dtype=np.bool_)
    clear = np.flatnonzero(windows.clear)
    phase = windows.phase[clear]
    braking = names_in(drive.phases, {BRAKING_PHASE})[phase]
    pulling = names_in(drive.phases, {ACCELERATION_PHASE})[phase]
    group = 2 * windows.location[clear] + braking
    on_its_own = np.bincount(group)[group] >= ORDER_LINE_MIN_POINTS
    # The pooled groups, braking or not, below every sensor's.
    group = np.where(on_its_own, group + 2, braking)
    for code in np.unique(group).tolist():
        members = group == code
        at = clear[members]
        masked[at] = _off_the_line(
            windows.predicted_hz[at], windows.matched_hz[at], pulling[members], bin_hz, compliance
        )
    return masked


def _off_the_line(
    predicted_hz: npt.NDArray[np.float64],
    matched_hz: npt.NDArray[np.float64],
    pulling: npt.NDArray[np.bool_],
    bin_hz: float,
    compliance: float,
) -> npt.NDArray[np.bool_]:
    """Which of a group of clear matches are off the order's spectral line.

    Each match is its predicted frequency, its matched peak's and whether it
    is under a pull. An order is a line: its peak sits on the prediction
    times one constant factor (a slightly-off tyre size or ratio) to within
    the speed reading's error. A hard pull moves it: the drive torque makes
    the driven wheels slip a few percent faster than the road (and a lagging
    speed reading lags the prediction the same way), so the matches under a
    pull have a line of their own when there are enough of them to place it.
    Broadband content filling the tolerance window, such as a road-excited
    resonance hump, puts a local-maximum peak somewhere in the window in most
    windows, scattered across it. A group with under ``ORDER_LINE_MIN_SHARE``
    on its lines has no line: every match is off it.

    A line is placed on the matches where the tolerance window is wide enough
    to tell scatter from a line (``ORDER_LINE_MIN_TOLERANCE_WIDTHS``); with too
    few of them the group is not judged. Once placed, it holds every match: a
    window too narrow to place it in (a wheel order under about 8 Hz) still
    shows a peak off it, such as road noise that the overlapping spectra hold
    at one frequency while the prediction sweeps past. An order's peak is on
    its line in any window.
    """
    half_width_hz = line_width_hz(predicted_hz, bin_hz)
    judged = _judged(predicted_hz, half_width_hz, compliance)
    if np.count_nonzero(judged) < ORDER_LINE_MIN_POINTS:
        return np.zeros(predicted_hz.size, dtype=np.bool_)
    ratio = matched_hz / predicted_hz
    scale = np.where(
        pulling,
        _line_scale(ratio, judged & pulling, judged),
        _line_scale(ratio, judged & ~pulling, judged),
    )
    off = np.abs(matched_hz - scale * predicted_hz) > half_width_hz
    if off.size - np.count_nonzero(off) < ORDER_LINE_MIN_SHARE * off.size:
        return np.ones(off.size, dtype=np.bool_)
    return off


def _judged(
    predicted_hz: npt.NDArray[np.float64],
    half_width_hz: npt.NDArray[np.float64],
    compliance: float,
) -> npt.NDArray[np.bool_]:
    """The matches whose tolerance window is wide enough to place a line in."""
    return (
        order_peak_tolerances_hz(predicted_hz, path_compliance=compliance)
        >= ORDER_LINE_MIN_TOLERANCE_WIDTHS * half_width_hz
    )


def _line_scale(
    ratio: npt.NDArray[np.float64], own: npt.NDArray[np.bool_], judged: npt.NDArray[np.bool_]
) -> float:
    """The line's factor over the prediction (*ratio*) on its *own* matches, else the *judged*."""
    placed_on = own if np.count_nonzero(own) >= ORDER_LINE_MIN_POINTS else judged
    return float(np.median(ratio[placed_on]))


@dataclass(slots=True)
class LineReads:
    """Every window's read at the order's line, and the windows whose line could not be read."""

    cells: TrackedCells
    # Each window's line read (an index into the arrays below; -1 where it has none).
    read_at: npt.NDArray[np.intp]
    # Windows whose line's band or flanks run off the spectrum's edge.
    off_edge: npt.NDArray[np.bool_]
    # Each line read's cell (an index into ``cell_keys``), line and how far it swept.
    line_cell: npt.NDArray[np.intp] = field(default_factory=lambda: np.empty(0, dtype=np.intp))
    cell_keys: list[CellKey] = field(default_factory=list)
    line_hz: npt.NDArray[np.float64] = field(default_factory=lambda: np.empty(0))
    line_half_width_hz: npt.NDArray[np.float64] = field(default_factory=lambda: np.empty(0))


def read_order_line(
    windows: HypothesisWindows,
    masked: npt.NDArray[np.bool_],
    drive: DriveFacts,
    tones: Sequence[Sequence[RingingTone]],
    *,
    window_s: float,
    bin_hz: float,
    compliance: float,
    braking_alone: bool,
) -> LineReads:
    """Every window read at the order's line, grouped by sensor, speed bin and driving phase.

    Every window whose spectrum the post-stop analysis rebuilt from the raw
    capture is read at the order's line, whatever louder content the window
    holds elsewhere: at the frequency the clear matches place the line
    (``_tracked_line_scale``, from the windows whose line held still), over
    the band the line swept while the speed changed
    (``line_half_width_hz``). A window whose read reaches one of its sensor's
    ringing tones or that tone's leak (*tones*, see ``ringing_tones``) is not
    read: the tone's level is no part of the order's. Each read comes with two
    control reads ``CONTROL_REACHES`` of its reach either side of the line,
    where the order is not, which place the floor's scatter
    (``TrackedCells``, which *braking_alone* is for: the order can be there
    only while braking). See "Order-tracked reads" in docs/order_tracking.md.

    The windows' lines are placed as arrays and every read is taken at once
    (``line_reads``), then filed in window order: the same values as one
    window at a time, at a fraction of the cost.
    """
    window_samples = windows.sample
    predicted_hz = windows.predicted_hz
    reads = LineReads(
        TrackedCells(window_s, (), _NO_READS, _NO_READS, braking_alone=braking_alone),
        np.full(window_samples.size, -1, dtype=np.intp),
        np.zeros(window_samples.size, dtype=np.bool_),
    )
    spectral = np.flatnonzero(drive.spectral[window_samples])
    if not spectral.size:
        return reads
    speed_kmh = drive.speed_kmh[window_samples]
    rate = drive.speed_rate[window_samples]
    # A window's peak lands anywhere on the stretch its line swept, so only the
    # windows whose line held still within a peak's width place the line.
    held_width_hz = line_width_hz(predicted_hz, bin_hz)
    swept_by = _swept_half_widths(predicted_hz, speed_kmh, rate, window_s)
    swept = swept_by > held_width_hz
    scale = _tracked_line_scale(windows, masked | swept, bin_hz, compliance)
    line_hz = scale * predicted_hz[spectral]
    half_width_hz = _swept_half_widths(line_hz, speed_kmh[spectral], rate[spectral], window_s)
    reach_hz = line_reach_hz(half_width_hz, bin_hz)
    offset_hz = CONTROL_REACHES * reach_hz
    # Every read is planned as arrays and taken at once (``line_reads``), then
    # filed by cell in window order.
    lower_hz = line_hz - offset_hz
    upper_hz = line_hz + offset_hz
    sample_of = window_samples[spectral]
    planned = np.ones(spectral.size, dtype=np.bool_)
    with_controls = np.stack(
        (planned, ~(lower_hz < MIN_ANALYSIS_FREQ_HZ), ~(upper_hz < MIN_ANALYSIS_FREQ_HZ)), axis=1
    )
    for position, sample_idx in enumerate(sample_of.tolist()):
        ringing = tones[sample_idx]
        if not ringing:
            continue
        reach = float(reach_hz[position])
        if any(tone.takes_in(float(line_hz[position]), reach) for tone in ringing):
            planned[position] = False
            continue
        for side, control_hz in ((1, lower_hz[position]), (2, upper_hz[position])):
            if any(tone.takes_in(float(control_hz), reach) for tone in ringing):
                with_controls[position, side] = False
    entries = np.flatnonzero(planned)
    if not entries.size:
        return reads
    included = with_controls[entries]
    owner = np.broadcast_to(np.arange(entries.size)[:, None], included.shape)[included]
    column = np.broadcast_to(np.arange(3), included.shape)[included]
    entry_samples = sample_of[entries]
    excess, flanks, taken = line_reads(
        drive.spectra,
        entry_samples[owner],
        np.stack((line_hz, lower_hz, upper_hz), axis=1)[entries][included],
        half_width_hz[entries][owner],
    )
    # A window whose line could not be read is off the edge, with its controls.
    main = column == 0
    entry_taken = taken[main]
    window_of = spectral[entries]
    reads.off_edge[window_of[~entry_taken]] = True
    kept = np.flatnonzero(entry_taken)
    kept_samples = entry_samples[kept]
    # The cells in the order their first read comes, as one read at a time files them.
    drive_cell = drive.cell_of[kept_samples]
    cells_read, first_read = np.unique(drive_cell, return_index=True)
    cells_in_order = cells_read[np.argsort(first_read, kind="stable")]
    cell_number = np.empty(len(drive.cells), dtype=np.intp)
    cell_number[cells_in_order] = np.arange(cells_in_order.size)
    kept_cell = cell_number[drive_cell]
    entry_cell = np.full(entries.size, -1, dtype=np.intp)
    entry_cell[kept] = kept_cell
    control = ~main & taken & entry_taken[owner]
    reads.cell_keys = [drive.cells[cell] for cell in cells_in_order.tolist()]
    reads.cells = TrackedCells(
        window_s,
        reads.cell_keys,
        CellReads(kept_cell, excess[main][kept], flanks[main][kept], drive.t_s[kept_samples]),
        CellReads(entry_cell[owner[control]], excess[control], flanks[control]),
        braking_alone=braking_alone,
    )
    positions = entries[kept]
    reads.read_at[window_of[kept]] = np.arange(kept.size)
    reads.line_cell = kept_cell
    reads.line_hz = line_hz[positions]
    reads.line_half_width_hz = half_width_hz[positions]
    return reads


def _swept_half_widths(
    hz: npt.NDArray[np.float64],
    speed_kmh: npt.NDArray[np.float64],
    rate_kmh_per_s: npt.NDArray[np.float64],
    window_s: float,
) -> npt.NDArray[np.float64]:
    """``line_half_width_hz`` of each line (0 where the speed is unknown or 0)."""
    half_width_hz = np.zeros_like(hz)
    moving = ~(speed_kmh <= 0)
    half_width_hz[moving] = (
        hz[moving] * np.abs(rate_kmh_per_s[moving]) * window_s / (2.0 * speed_kmh[moving])
    )
    return half_width_hz


def _tracked_line_scale(
    windows: HypothesisWindows, excluded: npt.NDArray[np.bool_], bin_hz: float, compliance: float
) -> float:
    """The order line's factor over its prediction where the clear matches place one, else 1."""
    placing = np.flatnonzero(windows.clear & ~excluded)
    predicted_hz = windows.predicted_hz[placing]
    judged = _judged(predicted_hz, line_width_hz(predicted_hz, bin_hz), compliance)
    if np.count_nonzero(judged) < ORDER_LINE_MIN_POINTS:
        return 1.0
    return _line_scale(windows.matched_hz[placing] / predicted_hz, judged, judged)
