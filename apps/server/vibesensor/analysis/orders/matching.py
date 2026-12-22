"""Match an order hypothesis against a drive's windows, each heard or not."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import NamedTuple, cast

import numpy as np
import numpy.typing as npt

from vibesensor.analysis.constants import (
    MIN_ANALYSIS_FREQ_HZ,
)
from vibesensor.analysis.math_utils import ramp
from vibesensor.analysis.orders.match_accumulator import MatchedWindows, OrderMatchAccumulator
from vibesensor.analysis.orders.order_line import (
    LineReads,
    fft_bin_hz,
    line_width_hz,
    off_line_windows,
    read_order_line,
)
from vibesensor.analysis.orders.physics import OrderHypothesis, ReferenceColumns
from vibesensor.analysis.orders.tracking import (
    CellKey,
    TrackedCells,
    window_duration_s,
)
from vibesensor.analysis.orders.windows import (
    BRAKING_PHASE,
    DRIVING_PHASE,
    GUIDED_COAST_PHASE,
    DriveFacts,
    HypothesisWindows,
    PeakTable,
    names_in,
)
from vibesensor.domain.order_match import SensorOrderLevel
from vibesensor.dsp.fixed_tones import RingingTone
from vibesensor.dsp.line_significance import HEARD_OVER_FLOOR
from vibesensor.dsp.order_bands import order_peak_tolerances_hz
from vibesensor.dsp.window_spectrum import (
    peak_scale_g,
)
from vibesensor.recording.run_schema import RunMetadata

_HEARD_LOCATION_MIN_SHARE = 0.5
# A sensor counts towards corroboration (the zone credit's second sensor,
# the corroboration bonus) in full only from 0.10 over the heard bar
# (half the clearest sensor's clear rate), and a little just over it.
_CORROBORATION_RAMP = 0.10


def match_samples_for_hypothesis(
    peaks: PeakTable,
    tones: Sequence[Sequence[RingingTone]],
    hypothesis: OrderHypothesis,
    context: RunMetadata,
    references: ReferenceColumns,
    drive: DriveFacts,
    has_phases: bool,
) -> OrderMatchAccumulator:
    """Match one hypothesis against all samples, then classify each match as heard or not.

    A match is heard when its peak stands at least ``HEARD_OVER_FLOOR``
    (6 dB) over its own window's floor at a sensor that hears the order (see
    ``_sensors_that_hear``). The matcher takes the nearest peak in the tolerance
    band whatever its level, so it also lands on floor-level road noise near
    the predicted frequency at every sensor; such a match is not heard. A
    window whose clear match is off the order's line (``_off_the_line``) holds
    broadband content louder than the order could be seen through: it is not a
    chance to hear the order, like a window whose order lies under the analysis
    floor.
    """
    windows, verdicts, cells, heard_cells = _match(
        peaks, tones, hypothesis, context, references, drive
    )
    sources, first = np.unique(references.source[windows.sample], return_index=True)
    ref_sources = {
        references.source_names[source]
        for source in sources[np.argsort(first, kind="stable")].tolist()
    }
    kept = verdicts.kept
    kept_location = windows.location[kept]
    matched = verdicts.matched
    location_names = [name or None for name in drive.locations]
    possible_by_location, matched_by_location = _tally(kept_location, location_names, matched)
    clear_by_location = _tally(kept_location, location_names, verdicts.clear)[1]
    possible_by_speed_bin, matched_by_speed_bin = _tally(
        windows.speed_bin[kept], drive.speed_bins, matched
    )
    possible_by_phase, matched_by_phase = _tally(windows.phase[kept], drive.phases, matched)

    shares = _clear_shares(possible_by_location, clear_by_location)
    heard_locations = _sensors_that_hear(shares)
    heard = verdicts.clear & names_in(drive.locations, heard_locations)[kept_location]
    kept_speed_bin = windows.speed_bin[kept]
    has_speed_bin = np.array([name is not None for name in drive.speed_bins], dtype=np.bool_)
    heard_speed_bins = kept_speed_bin[heard & has_speed_bin[kept_speed_bin]]
    braking = names_in(drive.phases, {BRAKING_PHASE})[windows.phase[kept]]
    heard_speeds = {drive.speed_bins[code] for code in set(heard_speed_bins.tolist())}
    braking_speeds = {
        drive.speed_bins[code]
        for code in set(kept_speed_bin[heard & has_speed_bin[kept_speed_bin] & braking].tolist())
    }
    heard_cell_phases = {phase for _location, _speed, phase in heard_cells}
    matched_samples = windows.sample[kept][matched]
    return OrderMatchAccumulator(
        possible=int(kept.size),
        matches=MatchedWindows(
            sample=matched_samples,
            speed_kmh=drive.recorded_speed_kmh[matched_samples],
            predicted_hz=windows.predicted_hz[kept][matched],
            matched_hz=verdicts.matched_hz[matched],
            rel_error=verdicts.rel_error[matched],
            amp=verdicts.amp[matched],
            floor=windows.floor[kept][matched],
            location=kept_location[matched],
            phase=windows.phase[kept][matched],
            speed_bin=kept_speed_bin[matched],
            heard=heard[matched],
            locations=drive.locations,
            phases=drive.phases,
            speed_bins=drive.speed_bins,
            sample_t_s=drive.sample_t_s,
            sample_speed_kmh=drive.sample_speed_kmh,
        ),
        ref_sources=ref_sources,
        possible_by_speed_bin=possible_by_speed_bin,
        matched_by_speed_bin=_nonzero(matched_by_speed_bin),
        possible_by_phase=possible_by_phase,
        matched_by_phase=_nonzero(matched_by_phase),
        possible_by_location=possible_by_location,
        matched_by_location=_nonzero(matched_by_location),
        has_phases=has_phases,
        compliance=hypothesis.path_compliance,
        heard_locations=heard_locations,
        corroboration=_corroboration(shares),
        possible_sample=windows.sample[kept],
        possible_location=kept_location,
        # The guided coast-down in neutral is a test, with the engine idling.
        sensor_levels=cells.sensor_levels(heard_speeds, (DRIVING_PHASE, BRAKING_PHASE)),
        braking_sensor_levels=cells.sensor_levels(braking_speeds, (BRAKING_PHASE,)),
        phase_heard_rate=_phase_heard_rate(
            matched, braking, heard_cells, heard_locations, kept_location, drive
        ),
        rescue_phases=frozenset(
            key for key in possible_by_phase if _drive_phase(key) in heard_cell_phases
        ),
    )


def matched_peaks_for_hypothesis(
    peaks: PeakTable,
    tones: Sequence[Sequence[RingingTone]],
    hypothesis: OrderHypothesis,
    context: RunMetadata,
    references: ReferenceColumns,
    drive: DriveFacts,
) -> tuple[npt.NDArray[np.intp], npt.NDArray[np.float64]]:
    """The samples a hypothesis matched, ascending, and each one's matched peak in Hz.

    ``match_samples_for_hypothesis(...).matches``' ``sample`` and
    ``matched_hz``, without the rest of the accumulator.
    """
    windows, verdicts, _cells, _heard_cells = _match(
        peaks, tones, hypothesis, context, references, drive
    )
    matched = verdicts.matched
    return windows.sample[verdicts.kept][matched], verdicts.matched_hz[matched]


def _match(
    peaks: PeakTable,
    tones: Sequence[Sequence[RingingTone]],
    hypothesis: OrderHypothesis,
    context: RunMetadata,
    references: ReferenceColumns,
    drive: DriveFacts,
) -> tuple[HypothesisWindows, _Verdicts, TrackedCells, dict[CellKey, SensorOrderLevel]]:
    """One hypothesis's windows, their verdicts (``_tracked``), its line reads and heard cells."""
    compliance = hypothesis.path_compliance
    # Each window: a sample with peaks or a spectrum, whose order is placed.
    # Peaks under the analysis floor are not analysed (``DriveTable``), so a
    # window whose order lies there could never show it: it is not a chance
    # to hear the order (a wheel order at town speeds, the end of a stop).
    predicted_hz = references.hz * hypothesis.order
    eligible = np.flatnonzero(
        (peaks.any | drive.spectral) & references.known & ~(predicted_hz < MIN_ANALYSIS_FREQ_HZ)
    )
    predicted = predicted_hz[eligible]
    within, matched_hz, amplitude_g, relative_error = _nearest_peaks(
        peaks, eligible, predicted, compliance
    )
    location = drive.location_of[eligible]
    floor = drive.floor[eligible]
    located = np.array([bool(name) for name in drive.locations], dtype=np.bool_)
    windows = HypothesisWindows(
        sample=eligible,
        predicted_hz=predicted,
        location=location,
        speed_bin=drive.speed_bin_of[eligible],
        phase=drive.phase_of[eligible],
        floor=floor,
        matched=within,
        matched_hz=matched_hz,
        amp=amplitude_g,
        rel_error=relative_error,
        clear=within & located[location] & (amplitude_g >= HEARD_OVER_FLOOR * floor),
    )

    bin_hz = fft_bin_hz(context)
    masked = off_line_windows(windows, drive, bin_hz, compliance)
    reads = read_order_line(
        windows,
        masked,
        drive,
        tones,
        window_s=window_duration_s(context),
        bin_hz=bin_hz,
        compliance=compliance,
        # Brake judder shakes at the wheel's order, only while braking.
        braking_alone=hypothesis.order_label_base == "wheel",
    )
    cells = reads.cells
    heard_cells = cells.heard_cells()
    verdicts = _tracked(windows, drive, masked, reads, heard_cells, cells.heard_phases(), bin_hz)
    return windows, verdicts, cells, heard_cells


def _nearest_peaks(
    table: PeakTable,
    rows: npt.NDArray[np.intp],
    predicted_hz: npt.NDArray[np.float64],
    compliance: float,
) -> tuple[
    npt.NDArray[np.bool_], npt.NDArray[np.float64], npt.NDArray[np.float64], npt.NDArray[np.float64]
]:
    """Each sample's peak closest to its predicted frequency, within the order's tolerance.

    Whether the sample has one, its frequency, amplitude and error relative
    to the prediction, for the samples *rows* at *predicted_hz*: the first
    closest where two are as close. A sample without peaks has none.
    """
    distances = np.abs(table.hz[rows] - predicted_hz[:, None])
    nearest = distances.argmin(axis=1)
    picked = np.arange(rows.size), nearest
    delta_hz = distances[picked]
    within = ~(delta_hz > order_peak_tolerances_hz(predicted_hz, path_compliance=compliance))
    return (
        within,
        table.hz[rows, nearest],
        table.amp[rows, nearest],
        delta_hz / np.maximum(1e-9, predicted_hz),
    )


class _Verdicts(NamedTuple):
    """Each window's verdict on the order (``_tracked``), over the windows *kept* (in order)."""

    kept: npt.NDArray[np.intp]
    matched: npt.NDArray[np.bool_]
    clear: npt.NDArray[np.bool_]
    matched_hz: npt.NDArray[np.float64]
    rel_error: npt.NDArray[np.float64]
    amp: npt.NDArray[np.float64]


def _tracked(
    windows: HypothesisWindows,
    drive: DriveFacts,
    masked: npt.NDArray[np.bool_],
    reads: LineReads,
    heard: dict[tuple[str, str, str], SensorOrderLevel],
    hearing: Collection[tuple[str, str]],
    bin_hz: float,
) -> _Verdicts:
    """Each window's verdict on the order: from its tracked read where it has one.

    A window read at the order's line matches, and hears, the order where its
    cell hears it (``TrackedCells.heard_cells``), at that cell's level on a
    ranked peak's scale over the window's floor (``peak_scale_g``), whether
    or not the order ranked among the window's peaks. Where its cell
    does not, its ranked peak near the line still matches where the order is
    heard in that driving phase at some sensor (*hearing*, ``TrackedCells.heard_phases``),
    and the window does not match where it is not. Its frequency is its ranked
    peak's where one sits within the line's tolerance and sweep, else the
    line's. A window whose line could not be read keeps its peak match: on a
    ringing tone (the tone hides the order from the read, not from the ranked
    peaks), at the spectrum's edge only at a sensor that hears the order in
    some phase (a floor-level peak at the spectrum's lowest bins is no
    evidence elsewhere), and in a summary-only run. A window off the order's
    line (``off_line_windows``) keeps no peak match. A window in the guided
    coast-down is judged by its ranked peak alone, as the coast test judges
    it (``diagnosis._speed_dependence``): a cell there spans the shift into
    neutral, where an engine order still sounds for a window or two.
    """
    hearing_locations = {location for location, _phase in hearing}
    hearing_phases = {phase for _location, phase in hearing}
    count = windows.sample.size
    # Each cell's verdict, with one more for the windows without a read (-1).
    levels = [heard.get(key) if key[2] != GUIDED_COAST_PHASE else None for key in reads.cell_keys]
    cell_tracked = np.array([level is not None for level in levels] + [False], dtype=np.bool_)
    cell_unheard = np.array(
        [key[2] not in hearing_phases for key in reads.cell_keys] + [False], dtype=np.bool_
    )
    read = reads.read_at >= 0
    cell = np.full(count, -1, dtype=np.intp)
    cell[read] = reads.line_cell[reads.read_at[read]]
    tracked = cell_tracked[cell]
    off_hearing = ~names_in(drive.locations, hearing_locations)[windows.location]
    unheard = ~tracked & np.where(read, cell_unheard[cell], reads.off_edge & off_hearing)
    as_is = ~tracked & ~unheard & ~masked
    matched_hz = windows.matched_hz.copy()
    rel_error = windows.rel_error.copy()
    amp = windows.amp.copy()
    at = np.flatnonzero(tracked)
    if at.size:
        lines = reads.read_at[at]
        line_hz = reads.line_hz[lines]
        predicted_hz = windows.predicted_hz[at]
        peak_hz = windows.matched_hz[at]
        on_line = windows.matched[at] & (
            np.abs(peak_hz - line_hz)
            <= line_width_hz(line_hz, bin_hz) + reads.line_half_width_hz[lines]
        )
        tracked_hz = np.where(on_line, peak_hz, line_hz)
        matched_hz[at] = tracked_hz
        rel_error[at] = np.abs(tracked_hz - predicted_hz) / predicted_hz
        amp[at] = [
            peak_scale_g(cast("SensorOrderLevel", levels[cell_index]).level_g, floor)
            for cell_index, floor in zip(cell[at].tolist(), windows.floor[at].tolist(), strict=True)
        ]
    kept = np.flatnonzero(tracked | unheard | as_is)
    located = np.array([bool(name) for name in drive.locations], dtype=np.bool_)
    return _Verdicts(
        kept=kept,
        matched=(tracked | (as_is & windows.matched))[kept],
        clear=((tracked & located[windows.location]) | (as_is & windows.clear))[kept],
        matched_hz=matched_hz[kept],
        rel_error=rel_error[kept],
        amp=amp[kept],
    )


def _clear_shares(
    possible_by_location: dict[str, int], clear_by_location: dict[str, int]
) -> dict[str, float]:
    """Each sensor's clear rate as a share of the clearest sensor's (empty when none is clear)."""
    rates = {
        location: clear_by_location.get(location, 0) / possible
        for location, possible in possible_by_location.items()
        if possible > 0
    }
    best = max(rates.values(), default=0.0)
    if best <= 0:
        return {}
    return {location: rate / best for location, rate in rates.items()}


def _sensors_that_hear(shares: dict[str, float]) -> frozenset[str]:
    """The sensors where the order is clear at least half as often as where it is clearest.

    A vibration fades with distance from its source, so the far sensors see it
    rarely or never.
    """
    return frozenset(
        location for location, share in shares.items() if share >= _HEARD_LOCATION_MIN_SHARE
    )


def _corroboration(shares: dict[str, float]) -> float:
    """How many sensors hear the order, graded by how clearly (0 when none does).

    The clearest sensor counts 1. Another counts in full from
    ``_CORROBORATION_RAMP`` over the heard bar (``_sensors_that_hear``) and a
    little just over it, so a share a hair either side of the bar moves the
    count, and the scores built on it, only a little.
    """
    low = _HEARD_LOCATION_MIN_SHARE
    return sum(ramp(share, low, low + _CORROBORATION_RAMP) for share in shares.values())


def _tally(
    codes: npt.NDArray[np.intp], names: Sequence[str | None], matched: npt.NDArray[np.bool_]
) -> tuple[dict[str, int], dict[str, int]]:
    """The windows and the *matched* windows by name, each name in the order it first comes.

    *codes* index *names*; a window whose name is ``None`` is not counted.
    A name with no matched window counts 0 among the matched.
    """
    seen, first = np.unique(codes, return_index=True)
    windows = np.bincount(codes, minlength=len(names)).tolist()
    hits = np.bincount(codes[matched], minlength=len(names)).tolist()
    possible: dict[str, int] = {}
    in_match: dict[str, int] = {}
    for code in seen[np.argsort(first, kind="stable")].tolist():
        name = names[code]
        if name is not None:
            possible[name] = windows[code]
            in_match[name] = hits[code]
    return possible, in_match


def _nonzero(counts: dict[str, int]) -> dict[str, int]:
    return {key: count for key, count in counts.items() if count}


def _drive_phase(phase_key: str | None) -> str:
    """The driving phase a phase label is tracked in: braking, or the rest of the drive."""
    return BRAKING_PHASE if phase_key == BRAKING_PHASE else DRIVING_PHASE


def _phase_heard_rate(
    matched: npt.NDArray[np.bool_],
    braking: npt.NDArray[np.bool_],
    heard_cells: Collection[tuple[str, str, str]],
    heard_locations: frozenset[str],
    location: npt.NDArray[np.intp],
    drive: DriveFacts,
) -> float | None:
    """The match rate over the driving phases the order is heard in, where it is not heard driving.

    An order heard only while braking (brake judder) is absent from the
    windows between stops; its heard sensors' match rate is taken over their
    braking windows alone. ``None`` where the order is heard driving, or by
    no sensor. *matched*, *braking* and *location* are the windows'.
    """
    heard_in = {phase for location, _speed, phase in heard_cells if location in heard_locations}
    # Braking is the only other phase a window is tracked in (``_drive_phase``).
    if DRIVING_PHASE in heard_in or BRAKING_PHASE not in heard_in:
        return None
    heard_at = names_in(drive.locations, heard_locations)
    in_phase = heard_at[location] & braking
    windows = int(np.count_nonzero(in_phase))
    if not windows:
        return None
    return int(np.count_nonzero(matched[in_phase])) / windows
