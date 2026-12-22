"""The timing, speed and phase context of one run that every later analysis step reads."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from vibesensor.analysis._sample_metrics import run_noise_baseline_g_from_table
from vibesensor.analysis.constants import SPEED_COVERAGE_MIN_PCT, SPEED_MIN_POINTS
from vibesensor.analysis.drive_table import DriveTable, build_drive_table
from vibesensor.analysis.phase_segmentation import segment_run_phases
from vibesensor.analysis.speed_profile_helpers import (
    speed_constancy,
    speed_stats,
    speed_steadiness,
)
from vibesensor.common.time_utils import parse_iso8601
from vibesensor.domain.driving_segment import DrivingPhase, DrivingSegment
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sample_columns import SampleColumns
from vibesensor.recording.sample_peaks import SamplePeaks
from vibesensor.summary.contracts import SpeedStatsResponse


@dataclass(frozen=True)
class PreparedRunData:
    """Timing, speed and phase context of one run, computed once by :func:`prepare_run_data`."""

    duration_s: float
    # Of the samples with a speed over 0.
    speed_stats: SpeedStatsResponse
    # Enough of them to analyse the run's road-speed orders.
    speed_sufficient: bool
    per_sample_phases: list[DrivingPhase]
    phase_segments: list[DrivingSegment]
    # The samples as columns, with their analysed peaks.
    drive_table: DriveTable
    run_noise_baseline_g: float | None

    @property
    def speed_steadiness(self) -> float:
        """How steady the speed was, 0 to 1 (``speed_steadiness``)."""
        return speed_steadiness(self.speed_stats["stddev_kmh"], self.speed_stats["range_kmh"])

    @property
    def speed_constancy(self) -> float:
        """How constant the speed was, 0 to 1 (``speed_constancy``)."""
        return speed_constancy(self.speed_stats["stddev_kmh"])


def prepare_run_data(
    metadata: RunMetadata, samples: SampleColumns, peaks: SamplePeaks
) -> PreparedRunData:
    """Compute the run's shared timing, speed and phase context; *peaks* are the samples' peaks."""
    speeds: list[float] = samples.speed_kmh[samples.speed_kmh > 0].tolist()
    speed_share_pct = len(speeds) / len(samples) * 100.0 if len(samples) else 0.0
    per_sample_phases, phase_segments = segment_run_phases(samples)
    drive_table = build_drive_table(samples, peaks)
    return PreparedRunData(
        duration_s=_run_duration_s(metadata, samples),
        speed_stats=speed_stats(speeds),
        speed_sufficient=(
            speed_share_pct >= SPEED_COVERAGE_MIN_PCT and len(speeds) >= SPEED_MIN_POINTS
        ),
        per_sample_phases=per_sample_phases,
        phase_segments=phase_segments,
        drive_table=drive_table,
        run_noise_baseline_g=run_noise_baseline_g_from_table(drive_table),
    )


def _run_duration_s(metadata: RunMetadata, samples: SampleColumns) -> float:
    """The run's duration: from its start and end times, else to its last sample."""
    start = parse_iso8601(metadata.start_time_utc)
    end = parse_iso8601(metadata.end_time_utc)
    if start is not None and end is not None:
        return max(0.0, (end - start).total_seconds())
    return float(np.nanmax(samples.t_s, initial=0.0))
