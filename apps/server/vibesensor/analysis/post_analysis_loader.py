"""Run loading and bounded sampling for background post-analysis."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import ceil
from typing import TYPE_CHECKING

import numpy as np
import numpy.typing as npt

from vibesensor.recording.raw_capture import RawCaptureManifest, RawRunCapture
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sample_columns import SampleColumns
from vibesensor.recording.sample_peaks import SamplePeaks

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB
    from vibesensor.history.sample_store import SampleSelectionColumns

_MAX_POST_ANALYSIS_SAMPLES = 12_000

# Reads the stored peaks of the loaded samples at the given positions (ascending).
type StoredPeaksReader = Callable[[Sequence[int]], SamplePeaks]


@dataclass(frozen=True, slots=True)
class SampleSelection:
    """Which of a run's stored rows are analysed: all of them, up to the cap."""

    indices: list[int]
    stride: int = 1
    method: str = "full"
    evenly_spaced_count: int = 0
    event_count: int = 0


@dataclass(frozen=True, slots=True)
class LoadedPostAnalysisRun:
    """One stored run, as the post-analysis reads it."""

    metadata: RunMetadata
    language: str
    # Loaded without their peaks: ``stored_peaks`` reads those, for the
    # samples the raw replay does not rebuild.
    samples: SampleColumns
    stored_peaks: StoredPeaksReader
    total_summary_row_count: int
    sampling: SampleSelection
    summary_duration_s: float | None = None
    raw_capture: RawRunCapture | None = None
    # Also there for a run whose raw capture files are gone or unusable.
    raw_capture_manifest: RawCaptureManifest | None = None


class RunNotAnalysableError(Exception):
    """The run has nothing to analyse; the message is stored as its error."""


def load_post_analysis_run(
    *,
    run_id: str,
    db: HistoryDB,
) -> LoadedPostAnalysisRun:
    """Load a run's metadata, its analysed summary rows, and its raw capture.

    A light pass reads only the columns that pick rows; only the kept rows (at
    most ``_MAX_POST_ANALYSIS_SAMPLES``) are decoded, into columns of the
    fields the analysis reads, so peak memory does not grow with the drive's
    length. Their stored peaks are read later, only for the samples the raw
    replay does not rebuild. A run without metadata or samples raises
    ``RunNotAnalysableError``.
    """
    stored_run = db.get_run(run_id)
    if stored_run is None:
        raise RunNotAnalysableError("Metadata not found or corrupt; cannot analyse")
    metadata = stored_run.metadata
    total_summary_row_count = max(0, int(stored_run.sample_count))

    columns = db.run_sample_selection_columns(run_id)
    if total_summary_row_count <= 0:
        total_summary_row_count = len(columns)
    selection = _select_post_analysis_rows(columns)
    samples, row_ids = db.load_run_sample_columns(
        run_id, columns.row_id[selection.indices].tolist()
    )
    if not len(samples):
        raise RunNotAnalysableError("No samples collected during run")
    summary_duration_s = _summary_duration_s(
        columns.t_s,
        total_summary_row_count=total_summary_row_count,
        feature_interval_s=metadata.feature_interval_s,
    )

    return LoadedPostAnalysisRun(
        metadata=metadata,
        language=metadata.language or "en",
        samples=samples,
        stored_peaks=_stored_peaks_reader(db, run_id, row_ids),
        total_summary_row_count=total_summary_row_count,
        summary_duration_s=summary_duration_s,
        sampling=selection,
        raw_capture=db.load_raw_capture(run_id),
        raw_capture_manifest=stored_run.raw_capture_manifest,
    )


def _stored_peaks_reader(db: HistoryDB, run_id: str, row_ids: Sequence[int]) -> StoredPeaksReader:
    def read(positions: Sequence[int]) -> SamplePeaks:
        return db.load_run_peaks_by_id(run_id, [row_ids[position] for position in positions])

    return read


def _summary_duration_s(
    t_s: npt.NDArray[np.float64],
    *,
    total_summary_row_count: int,
    feature_interval_s: float | None,
) -> float | None:
    observed_timestamps = t_s[np.isfinite(t_s) & (t_s >= 0.0)]
    if observed_timestamps.size:
        if observed_timestamps.size == 1:
            observed_duration_s = float(observed_timestamps[0])
            if feature_interval_s is not None and feature_interval_s > 0:
                observed_duration_s = max(observed_duration_s, feature_interval_s)
            if observed_duration_s > 0:
                return observed_duration_s
        else:
            observed_duration_s = max(
                0.0, float(observed_timestamps.max()) - float(observed_timestamps.min())
            )
            if observed_duration_s > 0:
                return observed_duration_s
    if feature_interval_s is not None and feature_interval_s > 0 and total_summary_row_count > 0:
        return float(total_summary_row_count) * float(feature_interval_s)
    return None


def _select_post_analysis_rows(columns: SampleSelectionColumns) -> SampleSelection:
    total_sample_count = len(columns)
    if total_sample_count <= _MAX_POST_ANALYSIS_SAMPLES:
        return SampleSelection(indices=list(range(total_sample_count)))
    event_budget = max(1, _MAX_POST_ANALYSIS_SAMPLES // 3)
    evenly_spaced_budget = max(1, _MAX_POST_ANALYSIS_SAMPLES - event_budget)
    evenly_spaced_indices = set(_evenly_spaced_tick_indices(columns.t_s, evenly_spaced_budget))
    event_indices = _event_preserving_indices(
        _event_scores(columns),
        bucket_count=event_budget,
        exclude=evenly_spaced_indices,
    )
    selected_indices = sorted(evenly_spaced_indices | set(event_indices))
    if len(selected_indices) < _MAX_POST_ANALYSIS_SAMPLES:
        taken = set(selected_indices)
        candidates = [
            index
            for index in _evenly_spaced_indices(
                total_sample_count,
                selection_count=min(total_sample_count, _MAX_POST_ANALYSIS_SAMPLES * 3),
            )
            if index not in taken
        ]
        # Spread over the whole run, not the first candidates.
        selected_indices.extend(
            candidates[position]
            for position in _evenly_spaced_indices(
                len(candidates),
                selection_count=_MAX_POST_ANALYSIS_SAMPLES - len(selected_indices),
            )
        )
        selected_indices.sort()
    return SampleSelection(
        indices=selected_indices[:_MAX_POST_ANALYSIS_SAMPLES],
        stride=ceil(total_sample_count / _MAX_POST_ANALYSIS_SAMPLES),
        method="event_preserving",
        evenly_spaced_count=len(evenly_spaced_indices),
        event_count=len(set(event_indices) - evenly_spaced_indices),
    )


def _evenly_spaced_tick_indices(t_s: npt.NDArray[np.float64], budget: int) -> list[int]:
    """At most *budget* rows: every row of evenly spaced ticks.

    Rows interleave the sensors tick by tick (one row per sensor per ``t_s``).
    Picking every n-th row would keep one sensor whenever n is a multiple of
    the sensor count; whole ticks keep every sensor at the same moments.
    """
    total = int(t_s.shape[0])
    if total == 0 or budget <= 0:
        return []
    # NaN differs from itself, so rows without a time are each their own tick.
    starts = np.flatnonzero(np.concatenate(([True], t_s[1:] != t_s[:-1])))
    ends = np.append(starts[1:], total)
    largest_tick = int((ends - starts).max())
    tick_budget = budget // largest_tick
    if tick_budget < 1:
        return _evenly_spaced_indices(total, selection_count=budget)
    return [
        index
        for tick in _evenly_spaced_indices(int(starts.shape[0]), selection_count=tick_budget)
        for index in range(int(starts[tick]), int(ends[tick]))
    ]


def _evenly_spaced_indices(total_sample_count: int, *, selection_count: int) -> list[int]:
    if total_sample_count <= 0 or selection_count <= 0:
        return []
    if selection_count >= total_sample_count:
        return list(range(total_sample_count))
    if selection_count == 1:
        return [0]
    last_index = total_sample_count - 1
    return sorted(
        {
            min(last_index, round((last_index * step) / float(selection_count - 1)))
            for step in range(selection_count)
        }
    )


def _event_scores(columns: SampleSelectionColumns) -> list[tuple[float, float, float]]:
    """Per-row loudness ``(strength dB, peak amp, top peak amp)``; missing ranks lowest."""
    return list(
        zip(
            np.nan_to_num(columns.vibration_strength_db, nan=-np.inf).tolist(),
            np.nan_to_num(columns.strength_peak_amp_g, nan=-np.inf).tolist(),
            np.nan_to_num(columns.top_peak_amp_g, nan=-np.inf).tolist(),
            strict=True,
        )
    )


def _event_preserving_indices(
    scores: Sequence[tuple[float, float, float]],
    *,
    bucket_count: int,
    exclude: set[int],
) -> list[int]:
    if bucket_count <= 0:
        return []
    total_sample_count = len(scores)
    selected: list[int] = []
    for bucket_index in range(bucket_count):
        start = (bucket_index * total_sample_count) // bucket_count
        end = ((bucket_index + 1) * total_sample_count) // bucket_count
        best_index: int | None = None
        best_score: tuple[float, float, float] | None = None
        for sample_index in range(start, end):
            if sample_index in exclude:
                continue
            score = scores[sample_index]
            if best_score is None or score > best_score:
                best_index = sample_index
                best_score = score
        if best_index is not None:
            selected.append(best_index)
    return selected
