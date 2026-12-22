"""Vibration strength: the one place that turns a spectrum into peaks, floors and dB.

``compute_vibration_strength_db`` takes one combined spectrum (the live tick),
``compute_vibration_strength_rows`` many at once (the post-stop raw replay):
peaks, noise floor, and each peak's strength over that floor.
``vibration_strength_db_scalar`` is the dB formula itself,
``20*log10((peak+eps)/(floor+eps))``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite, log10
from typing import Final, NotRequired, TypedDict

import numpy as np
import numpy.typing as npt

from vibesensor.dsp.constants import PEAK_BANDWIDTH_HZ, PEAK_SEPARATION_HZ
from vibesensor.dsp.strength_bands import bucket_for_strength, buckets_for_strength_db_aligned

__all__ = [
    "CALIBRATION_PROFILE_ID",
    "PEAK_DETECTOR_VERSION",
    "PEAK_THRESHOLD_FLOOR_RATIO",
    "STRENGTH_ALGORITHM_VERSION",
    "STRENGTH_EPSILON_FLOOR_RATIO",
    "STRENGTH_EPSILON_MIN_G",
    "StrengthPeak",
    "StrengthRows",
    "VibrationStrengthMetrics",
    "combined_spectrum_amp_g",
    "compute_vibration_strength_db",
    "compute_vibration_strength_rows",
    "empty_vibration_strength_metrics",
    "percentile",
    "vibration_strength_db_scalar",
]

STRENGTH_EPSILON_MIN_G: Final[float] = 1e-9
STRENGTH_EPSILON_FLOOR_RATIO: Final[float] = 0.05
PEAK_THRESHOLD_FLOOR_RATIO: Final[float] = 2.6
LOCAL_FLOOR_HALF_WIDTH_HZ: Final[float] = 5.0
# A spectrum's ranked peaks kept, live and in the post-stop replay.
_TOP_PEAKS: Final[int] = 8
STRENGTH_ALGORITHM_VERSION: Final[str] = "strength-db-scalar-v1"
PEAK_DETECTOR_VERSION: Final[str] = "peak-band-rms-v1"
CALIBRATION_PROFILE_ID: Final[str] = "noise-floor-p20-v1"

ArrayLike = Sequence[float] | npt.NDArray[np.floating]


class StrengthPeak(TypedDict):
    hz: float
    amp: float
    vibration_strength_db: float
    strength_bucket: str | None
    # What the peak stands out from where it sits (``_peak_local_floors``). The
    # analysis reads it from recorded peaks; the live page does not need it.
    local_floor_amp_g: NotRequired[float]


class VibrationStrengthMetrics(TypedDict):
    vibration_strength_db: float
    peak_amp_g: float
    noise_floor_amp_g: float
    strength_bucket: str | None
    top_peaks: list[StrengthPeak]


@dataclass(frozen=True, slots=True, eq=False)
class StrengthRows:
    """Many spectra's strengths (``compute_vibration_strength_rows``), as columns.

    Per spectrum (row), its noise floor. Per peak, row by row, each row's in
    rank order: its row, frequency, band amplitude, strength (dB) and local
    floor; and where each row's peaks start (one more entry than rows). A
    row's strength is its first peak's.
    """

    noise_floor_amp_g: npt.NDArray[np.float64]
    peak_row: npt.NDArray[np.intp]
    peak_hz: npt.NDArray[np.float64]
    peak_amp: npt.NDArray[np.float64]
    peak_db: npt.NDArray[np.float64]
    peak_local_floor_amp_g: npt.NDArray[np.float64]
    peak_start: npt.NDArray[np.intp]

    def first_peak(self, column: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
        """Each row's first peak's value in *column*, a peak column; 0.0 without peaks."""
        firsts = np.zeros(self.peak_start.size - 1, dtype=np.float64)
        has_peaks = self.peak_start[1:] > self.peak_start[:-1]
        firsts[has_peaks] = column[self.peak_start[:-1][has_peaks]]
        return firsts

    def strength_buckets(self) -> list[str]:
        """Each row's strength bucket: its first peak's, or that of 0 dB without peaks."""
        return buckets_for_strength_db_aligned(self.first_peak(self.peak_db))

    def metrics(self, row: int) -> VibrationStrengthMetrics:
        """Row *row*'s strength, as ``compute_vibration_strength_db`` has it."""
        start, stop = int(self.peak_start[row]), int(self.peak_start[row + 1])
        top_peaks: list[StrengthPeak] = [
            {
                "hz": hz,
                "amp": amp,
                "vibration_strength_db": db,
                "strength_bucket": strength_bucket,
                "local_floor_amp_g": local_floor,
            }
            for hz, amp, db, strength_bucket, local_floor in zip(
                self.peak_hz[start:stop].tolist(),
                self.peak_amp[start:stop].tolist(),
                self.peak_db[start:stop].tolist(),
                buckets_for_strength_db_aligned(self.peak_db[start:stop]),
                self.peak_local_floor_amp_g[start:stop].tolist(),
                strict=True,
            )
        ]
        top_peak = top_peaks[0] if top_peaks else None
        return {
            "vibration_strength_db": top_peak["vibration_strength_db"] if top_peak else 0.0,
            "peak_amp_g": top_peak["amp"] if top_peak else 0.0,
            "noise_floor_amp_g": float(self.noise_floor_amp_g[row]),
            "strength_bucket": (
                top_peak["strength_bucket"] if top_peak else bucket_for_strength(0.0)
            ),
            "top_peaks": top_peaks,
        }


def empty_vibration_strength_metrics() -> VibrationStrengthMetrics:
    return {
        "vibration_strength_db": 0.0,
        "peak_amp_g": 0.0,
        "noise_floor_amp_g": 0.0,
        "strength_bucket": None,
        "top_peaks": [],
    }


def percentile(sorted_values: list[float], q: float) -> float:
    """Return the *q*-th percentile (0–1) of *sorted_values* via linear interpolation."""
    if not sorted_values:
        return 0.0
    return float(np.quantile(sorted_values, max(0.0, min(1.0, float(q)))))


def _row_quantiles(rows: npt.NDArray[np.floating], q: float) -> npt.NDArray[np.float64]:
    """Each row's linear-interpolation quantile *q* (0-1); 0.0 for empty rows.

    Of float32 rows as of the same values in float64: the order statistics
    are taken in the rows' own type (exact, and faster), the interpolation in
    float64.
    """
    if rows.shape[1] == 0:
        return np.zeros(rows.shape[0], dtype=np.float64)
    # The linear-interpolation quantile only needs the two bracketing order
    # statistics, so use partition instead of the heavier generic quantile path:
    # on the upper one, the lower one being the largest of those before it.
    position = q * float(rows.shape[1] - 1)
    lower_idx = int(position)
    upper_idx = int(np.ceil(position))
    partitioned = np.partition(rows, upper_idx, axis=1)
    upper_value = partitioned[:, upper_idx].astype(np.float64)
    if lower_idx == upper_idx:
        return upper_value
    lower_value = np.max(partitioned[:, :upper_idx], axis=1).astype(np.float64)
    return lower_value + (upper_value - lower_value) * (position - lower_idx)


def combined_spectrum_amp_g(axis_amp_g: npt.NDArray[np.floating]) -> npt.NDArray[np.float64]:
    """The combined amplitude (g) of *axis_amp_g*'s rows: ``sqrt(mean(axis_amp^2))`` per bin.

    One row per axis, each a single-sided FFT amplitude spectrum in g.
    """
    amp = np.where(np.isfinite(axis_amp_g), axis_amp_g, 0.0).astype(np.float64)
    combined: npt.NDArray[np.float64] = np.sqrt(np.sum(amp**2, axis=0) / float(amp.shape[0]))
    return combined


def _window_medians(
    values: npt.NDArray[np.floating],
    counted: npt.NDArray[np.bool_],
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.intp]]:
    """Per row, the median of *values* over the *counted* entries, and their count.

    Sorted in the values' own type (float32 sorts faster, to the same order),
    averaged in float64.
    """
    ordered = np.where(counted, values, np.inf)
    ordered.sort(axis=1)
    counts = np.count_nonzero(counted, axis=1)
    rows = np.arange(values.shape[0])
    lower = ordered[rows, np.maximum(counts - 1, 0) // 2]
    upper = ordered[rows, np.minimum(counts // 2, values.shape[1] - 1)]
    return 0.5 * np.add(lower, upper, dtype=np.float64), counts


def _peak_local_floors(
    *,
    freq_hz: npt.NDArray[np.float64],
    spectra: npt.NDArray[np.floating],
    floor_bins: npt.NDArray[np.bool_],
    rows: npt.NDArray[np.intp],
    center_indexes: npt.NDArray[np.intp],
) -> npt.NDArray[np.float64]:
    """What each peak (of ``spectra[rows]``) stands out from where it sits: its local floor.

    The median of the floor bins within ``LOCAL_FLOOR_HALF_WIDTH_HZ`` of the
    peak. Where peaks crowd that whole neighbourhood (no floor bin left), the
    median of every bin there: a peak among many is as strong as its crowd.
    """
    if not center_indexes.size:
        return np.empty(0, dtype=np.float64)
    half_bins = int(round(LOCAL_FLOOR_HALF_WIDTH_HZ / float(freq_hz[1] - freq_hz[0])))
    index = center_indexes[:, None] + np.arange(-half_bins, half_bins + 1, dtype=np.intp)[None, :]
    inside = (index >= 0) & (index < freq_hz.size)
    index = np.clip(index, 0, freq_hz.size - 1)
    values = spectra[rows[:, None], index]
    floors, floor_counts = _window_medians(values, inside & floor_bins[rows[:, None], index])
    crowded = floor_counts == 0
    if crowded.any():
        crowd_medians, _counts = _window_medians(values[crowded], inside[crowded])
        floors[crowded] = crowd_medians
    return floors


def _local_maxima(values: npt.NDArray[np.float64]) -> npt.NDArray[np.intp]:
    """Indexes of interior local maxima, ascending (``scipy.signal.find_peaks`` rules).

    A peak rises strictly from its left neighbour and falls strictly to its
    right one; a flat top counts once, at its middle (rounded down). The first
    and last samples are never peaks. Implemented in numpy because importing
    ``scipy.signal`` costs seconds on the Pi at server start.
    """

    if values.size < 3:
        return np.empty(0, dtype=np.intp)
    left = values[:-1]
    right = values[1:]
    if not np.any(left == right):
        # No flat tops (the usual spectrum): a peak is above both neighbours.
        return np.flatnonzero((right[:-1] > left[:-1]) & (left[1:] > right[1:])) + 1
    # Collapse runs of equal values; a peak is a run higher than both neighbours.
    run_starts = np.flatnonzero(np.concatenate(([True], right != left)))
    run_ends = np.append(run_starts[1:] - 1, values.size - 1)
    run_values = values[run_starts]
    is_peak = (run_values[1:-1] > run_values[:-2]) & (run_values[1:-1] > run_values[2:])
    return np.asarray((run_starts[1:-1][is_peak] + run_ends[1:-1][is_peak]) // 2, dtype=np.intp)


def _candidate_peaks(
    spectra: npt.NDArray[np.floating], thresholds: npt.NDArray[np.float64], limit: int
) -> tuple[npt.NDArray[np.intp], npt.NDArray[np.intp], npt.NDArray[np.intp]]:
    """Per spectrum, its *limit* highest local maxima at or above its threshold, highest first.

    The last bin also counts where it rises above its neighbour. Of equal
    maxima, the higher bin comes first. Returns each one's spectrum (row), bin
    and rank, row by row.
    """
    is_peak = np.zeros(spectra.shape, dtype=np.bool_)
    if spectra.shape[1] > 1:
        left, right = spectra[:, :-1], spectra[:, 1:]
        is_peak[:, 1:-1] = (right[:, :-1] > left[:, :-1]) & (left[:, 1:] > right[:, 1:])
        for row in np.flatnonzero((left == right).any(axis=1)).tolist():
            # A flat top counts once, at its middle (``_local_maxima``).
            is_peak[row] = False
            is_peak[row, _local_maxima(spectra[row])] = True
        is_peak[:, -1] = spectra[:, -1] > spectra[:, -2]
    is_peak &= spectra >= thresholds[:, None]
    # Each row's maxima from its last bin back, so that ranking them (a stable
    # sort) puts the higher bin of equal ones first.
    peak_rows, peak_indexes = (found[::-1] for found in np.nonzero(is_peak))
    order = np.lexsort((-spectra[peak_rows, peak_indexes], peak_rows))
    peak_rows, peak_indexes = peak_rows[order], peak_indexes[order]
    ranks = np.arange(peak_rows.size) - np.searchsorted(peak_rows, peak_rows)
    kept = ranks < limit
    return peak_rows[kept], peak_indexes[kept], ranks[kept]


def _band_bounds(
    freq_hz: npt.NDArray[np.float64], center_indexes: npt.NDArray[np.intp], half_width_hz: float
) -> tuple[npt.NDArray[np.intp], npt.NDArray[np.intp]]:
    """The bins ``[left, right)`` within *half_width_hz* of each centre bin."""
    center_hz = freq_hz[center_indexes]
    return (
        np.searchsorted(freq_hz, center_hz - half_width_hz, side="left"),
        np.searchsorted(freq_hz, center_hz + half_width_hz, side="right"),
    )


def _floor_bins(
    *,
    freq_hz: npt.NDArray[np.float64],
    rows: npt.NDArray[np.intp],
    peak_indexes: npt.NDArray[np.intp],
    row_count: int,
) -> npt.NDArray[np.bool_]:
    """Per spectrum (row), the bins further than ``PEAK_SEPARATION_HZ`` from each of its peaks.

    The peaks are given by their row and bin.
    """
    size = freq_hz.size
    # Each peak's excluded bins [left, right), every one of them, flat over the rows.
    lefts, rights = _band_bounds(freq_hz, peak_indexes, PEAK_SEPARATION_HZ)
    lengths = rights - lefts
    firsts = rows * size + lefts - (np.cumsum(lengths) - lengths)
    excluded = np.zeros(row_count * size, dtype=np.bool_)
    excluded[np.repeat(firsts, lengths) + np.arange(int(lengths.sum()))] = True
    return ~excluded.reshape(row_count, size)


# A bin and its neighbours, as offsets.
_NEIGHBOURS: Final[npt.NDArray[np.intp]] = np.array([-1, 0, 1], dtype=np.intp)


def _interpolated_peak_hz(
    freq_hz: npt.NDArray[np.float64],
    spectra: npt.NDArray[np.floating],
    rows: npt.NDArray[np.intp],
    indexes: npt.NDArray[np.intp],
) -> npt.NDArray[np.float64]:
    """Each peak's frequency between bins, from a parabola through its bins' log amplitudes.

    The parabola runs through the peak bin and its two neighbours. A tone's
    Hann-windowed peak is close to a Gaussian, whose log is that parabola, so
    its vertex lands within a few hundredths of a bin of the tone, where the
    peak bin alone is up to half a bin off. A peak on the spectrum's edge or
    beside a zero keeps its bin's frequency.
    """
    hz = freq_hz[indexes]
    inner = (indexes > 0) & (indexes < spectra.shape[1] - 1)
    row, idx = rows[inner], indexes[inner]
    with np.errstate(divide="ignore", invalid="ignore"):
        logs = np.log(spectra[row[:, None], idx[:, None] + _NEIGHBOURS], dtype=np.float64)
        log_l, log_c, log_r = logs[:, 0], logs[:, 1], logs[:, 2]
        offset = 0.5 * (log_l - log_r) / (log_l - 2.0 * log_c + log_r)
    bin_hz = freq_hz[idx + 1] - freq_hz[idx]
    hz[inner] = np.where(
        np.isfinite(offset), freq_hz[idx] + np.clip(offset, -0.5, 0.5) * bin_hz, freq_hz[idx]
    )
    return hz


def _peak_band_rms_amp_g(
    *,
    freq_hz: npt.NDArray[np.float64],
    spectra: npt.NDArray[np.floating],
    rows: npt.NDArray[np.intp],
    center_indexes: npt.NDArray[np.intp],
) -> npt.NDArray[np.float64]:
    """Each peak's RMS amplitude (g) over its spectrum's bins within ``PEAK_BANDWIDTH_HZ``."""
    lefts, rights = _band_bounds(freq_hz, center_indexes, PEAK_BANDWIDTH_HZ)
    # Each spectrum's running sum of squares: a band's sum is the difference
    # of those at its last bin and before its first (0 before the first bin).
    running = np.square(spectra, dtype=np.float64)
    np.cumsum(running, axis=1, out=running)
    before = np.where(lefts > 0, running[rows, np.maximum(lefts - 1, 0)], 0.0)
    # Rounding can leave a tiny band beside a loud one below zero.
    sums = np.maximum(running[rows, rights - 1] - before, 0.0)
    result: npt.NDArray[np.float64] = np.sqrt(sums / (rights - lefts))
    return result


def vibration_strength_db_scalar(
    *,
    peak_band_rms_amp_g: float,
    floor_amp_g: float,
) -> float:
    """Compute vibration strength in dB: ``20*log10((peak+eps)/(floor+eps))``.

    The epsilon, ``max(1e-9, floor * 0.05)``, avoids log(0) and sets a
    meaningful dynamic range floor. Non-finite or negative inputs are clamped
    to ``0.0`` before epsilon is applied.
    """
    _floor_raw = float(floor_amp_g)
    _band_raw = float(peak_band_rms_amp_g)
    floor = max(0.0, _floor_raw) if isfinite(_floor_raw) else 0.0
    band = max(0.0, _band_raw) if isfinite(_band_raw) else 0.0
    eps = max(STRENGTH_EPSILON_MIN_G, floor * STRENGTH_EPSILON_FLOOR_RATIO)
    return 20.0 * log10((band + eps) / (floor + eps))


def compute_vibration_strength_db(
    *, freq_hz: ArrayLike, combined_spectrum_amp_g_values: ArrayLike
) -> VibrationStrengthMetrics:
    """The strength of one combined spectrum on the ascending bins *freq_hz*.

    Its highest peaks, its noise floor, and the dominant peak's amplitude and
    strength over that floor. Each peak also carries its ``local_floor_amp_g``,
    what it stands out from where it sits (``_peak_local_floors``): a broad
    hump, such as the road ringing a wheel sensor's wheel hop, is the
    background of the peaks on it.
    """
    freq = np.asarray(freq_hz, dtype=np.float64)
    if freq.size == 0:
        return empty_vibration_strength_metrics()
    spectrum = np.asarray(combined_spectrum_amp_g_values)
    return compute_vibration_strength_rows(freq_hz=freq, spectra=spectrum[None, :]).metrics(0)


def compute_vibration_strength_rows(
    *, freq_hz: npt.NDArray[np.floating], spectra: npt.NDArray[np.floating]
) -> StrengthRows:
    """``compute_vibration_strength_db`` of each row of *spectra*, all on the bins *freq_hz*.

    Many spectra at once take a fraction of the time of one call each (the
    post-stop raw replay); each row's result is the one it has on its own.
    Float32 spectra (as the FFT gives them) are taken as the same values in
    float64: their order statistics are taken in float32, which is exact and
    faster, everything else in float64. There must be at least one bin.
    """
    if freq_hz.size == 0:
        raise ValueError("strength rows need at least one frequency bin")
    freq = np.asarray(freq_hz, dtype=np.float64)
    if spectra.dtype != np.float32:
        spectra = spectra.astype(np.float64, copy=False)
    combined = np.maximum(spectra, 0.0)
    if not np.isfinite(combined).all():
        combined = np.where(np.isfinite(combined), combined, 0.0)
    row_count = combined.shape[0]
    # The DC bin carries gravity, not vibration: it is no part of the noise.
    noise_bins = combined[:, 1:] if abs(freq[0]) <= 1e-12 else combined
    floor_p20 = _row_quantiles(noise_bins, 0.20)
    thresholds = np.maximum(
        floor_p20 * PEAK_THRESHOLD_FLOOR_RATIO, floor_p20 + STRENGTH_EPSILON_MIN_G
    )

    # Twice the peaks kept: some fall within another's separation below.
    rows, indexes, ranks = _candidate_peaks(combined, thresholds, _TOP_PEAKS * 2)
    floor_peaks = ranks < _TOP_PEAKS
    floor_bins = _floor_bins(
        freq_hz=freq,
        rows=rows[floor_peaks],
        peak_indexes=indexes[floor_peaks],
        row_count=row_count,
    )
    # The noise floor: the median of the bins away from the peaks, or the
    # P20 of every bin where the peaks leave none.
    floors, floor_counts = _window_medians(combined, floor_bins)
    crowded = floor_counts == 0
    floors[crowded] = _row_quantiles(combined[crowded], 0.20)

    peak_hz = _interpolated_peak_hz(freq, combined, rows, indexes)
    peak_amp = _peak_band_rms_amp_g(
        freq_hz=freq, spectra=combined, rows=rows, center_indexes=indexes
    )
    epsilons = np.maximum(STRENGTH_EPSILON_MIN_G, floors * STRENGTH_EPSILON_FLOOR_RATIO)[rows]
    peak_db = 20.0 * np.log10((peak_amp + epsilons) / (floors[rows] + epsilons))

    # Each row's candidates, strongest first; equal strengths keep their order
    # (a stable sort). Then, in that order, those at least
    # ``PEAK_SEPARATION_HZ`` from every one chosen before them, up to
    # ``_TOP_PEAKS``.
    ranked = np.lexsort((-peak_db, rows))
    chosen: list[int] = []
    chosen_hz: list[float] = []
    current_row = -1
    for position, row, hz in zip(
        ranked.tolist(), rows[ranked].tolist(), peak_hz[ranked].tolist(), strict=True
    ):
        if row != current_row:
            current_row = row
            chosen_hz = []
        if len(chosen_hz) >= _TOP_PEAKS:
            continue
        for existing_hz in chosen_hz:
            if abs(existing_hz - hz) < PEAK_SEPARATION_HZ:
                break
        else:
            chosen.append(position)
            chosen_hz.append(hz)

    picked = np.asarray(chosen, dtype=np.intp)
    peak_row = rows[picked]
    peak_start = np.zeros(row_count + 1, dtype=np.intp)
    np.cumsum(np.bincount(peak_row, minlength=row_count), out=peak_start[1:])
    return StrengthRows(
        noise_floor_amp_g=floors,
        peak_row=peak_row,
        peak_hz=peak_hz[picked],
        peak_amp=peak_amp[picked],
        peak_db=peak_db[picked],
        peak_local_floor_amp_g=_peak_local_floors(
            freq_hz=freq,
            spectra=combined,
            floor_bins=floor_bins,
            rows=peak_row,
            center_indexes=indexes[picked],
        ),
        peak_start=peak_start,
    )
