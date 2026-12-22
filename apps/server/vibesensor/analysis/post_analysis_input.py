"""A loaded run made ready to analyse: its strengths rebuilt from the raw capture."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from vibesensor.analysis.post_analysis_loader import LoadedPostAnalysisRun
from vibesensor.analysis.raw_capture_replay import WindowMean, replay_raw_windows
from vibesensor.dsp.strength_bands import bucket_for_strength
from vibesensor.dsp.vibration_strength import vibration_strength_db_scalar
from vibesensor.recording.sample_columns import SampleColumns
from vibesensor.recording.sample_peaks import SamplePeaks
from vibesensor.summary.analysis_metadata import AnalysisMetadataPayload
from vibesensor.summary.contracts import SummaryWarningResponse


@dataclass(frozen=True, slots=True)
class PostAnalysisRunInput:
    """One run ready to analyse, without its raw capture, which only the replay reads."""

    run: LoadedPostAnalysisRun
    peaks: SamplePeaks
    # What the raw replay found (``RawReplayResult``).
    window_means: list[WindowMean | None]
    raw_replay_metadata: AnalysisMetadataPayload
    raw_replay_warnings: list[SummaryWarningResponse]


def build_post_analysis_input(run: LoadedPostAnalysisRun) -> PostAnalysisRunInput:
    """Replay *run*'s raw capture over its samples.

    The replay rebuilds the samples it can (in place, with their peaks);
    the others keep their stored strengths, and their stored peaks are read.
    """
    replay = replay_raw_windows(
        samples=run.samples, metadata=run.metadata, raw_capture=run.raw_capture
    )
    peaks = replay.peaks
    stored = np.flatnonzero(~replay.rebuilt)
    if stored.size:
        peaks = peaks.with_peaks_of(stored, run.stored_peaks(stored.tolist()))
    _ensure_strength_metrics(run.samples, peaks)
    return PostAnalysisRunInput(
        run=replace(run, raw_capture=None),
        peaks=peaks,
        window_means=replay.window_means,
        raw_replay_metadata=replay.metadata,
        raw_replay_warnings=replay.warnings,
    )


def _ensure_strength_metrics(samples: SampleColumns, peaks: SamplePeaks) -> None:
    """Give each sample without a strength one from its peak (else its first peak) and floor."""
    first_peak_amps = peaks.first_amp()
    for row in np.flatnonzero(np.isnan(samples.vibration_strength_db)).tolist():
        peak_amp_g = float(samples.strength_peak_amp_g[row])
        first_peak_amp = float(first_peak_amps[row])
        # NaN (no peak amplitude, or a sample without peaks) is not over 0.
        if not peak_amp_g > 0 and first_peak_amp > 0:
            peak_amp_g = first_peak_amp
        floor_amp_g = float(samples.strength_floor_amp_g[row])
        if not (peak_amp_g > 0 and floor_amp_g > 0):
            continue
        vibration_strength_db = vibration_strength_db_scalar(
            peak_band_rms_amp_g=peak_amp_g,
            floor_amp_g=floor_amp_g,
        )
        samples.vibration_strength_db[row] = vibration_strength_db
        if samples.strength_bucket_of[row] < 0:
            samples.set_strength_buckets([row], [bucket_for_strength(vibration_strength_db)])
