"""Diagnostics analysis of one recorded run."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from vibesensor.analysis._sensor_locations import location_labels
from vibesensor.analysis.felt_ranking import rank_by_felt
from vibesensor.analysis.findings import build_findings
from vibesensor.analysis.mount_tilt import LooseMount, find_loose_mounts
from vibesensor.analysis.run_data_preparation import PreparedRunData, prepare_run_data
from vibesensor.analysis.run_suitability import (
    count_saturated_samples,
    frame_loss_counts,
    run_suitability_checks,
)
from vibesensor.analysis.speed_profile_helpers import run_speed_source
from vibesensor.analysis.top_cause_selection import select_top_causes
from vibesensor.domain.test_run import TestRun
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sample_columns import SampleColumns
from vibesensor.recording.sample_peaks import SamplePeaks
from vibesensor.report.i18n import normalize_lang
from vibesensor.speed.speed_source_config import speed_typed_in
from vibesensor.summary.contracts import RunSuitabilityCheck

__all__ = ["AnalysisResult", "MissingStrengthMetricsError", "analyze_run"]


class MissingStrengthMetricsError(ValueError):
    """The run has samples but none carries precomputed strength metrics.

    This happens when a recording is shorter than one analysis window per
    sensor. It is a property of the recorded data, not a worker bug.
    """


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """What the analysis of a completed run found (``analysis_result_to_summary`` stores it)."""

    metadata: RunMetadata
    samples: SampleColumns
    language: str
    prepared: PreparedRunData
    run_suitability: list[RunSuitabilityCheck]
    sensor_locations: list[str]
    test_run: TestRun
    # Sensors whose gravity reading turned on its own (``mount_tilt.py``).
    loose_mounts: tuple[LooseMount, ...]


def analyze_run(
    metadata: RunMetadata,
    samples: SampleColumns,
    peaks: SamplePeaks,
    *,
    window_means: Sequence[tuple[float, float, float] | None] = (),
    lang: str | None = None,
) -> AnalysisResult:
    """Run the full diagnostics pipeline on one run.

    *window_means* is each sample's raw window mean per axis (gravity and the
    car's own acceleration), in sample order; empty without the raw capture.
    """
    if len(samples) and np.isnan(samples.vibration_strength_db).all():
        raise MissingStrengthMetricsError(
            "Missing required precomputed strength metrics: vibration_strength_db"
        )
    prepared = prepare_run_data(metadata, samples, peaks)
    dropped_frames, overflow_drops = frame_loss_counts(samples)
    loose_mounts = find_loose_mounts(samples, window_means, metadata=metadata)
    run_suitability = run_suitability_checks(
        steady_speed=prepared.speed_stats["steady_speed"],
        speed_sufficient=prepared.speed_sufficient,
        manual_speed=speed_typed_in(run_speed_source(samples)),
        sensor_count=len({sensor_id for sensor_id in samples.sensor_ids()[1] if sensor_id}),
        reference_complete=metadata.reference_complete,
        saturated_samples=count_saturated_samples(samples, metadata.sensor_model),
        dropped_frames=dropped_frames,
        overflow_drops=overflow_drops,
        loose_mounts=len(loose_mounts),
    )
    findings = build_findings(metadata, samples, prepared)
    # Ranked by what the driver feels where a cabin or trunk sensor measured.
    top_causes = rank_by_felt(select_top_causes(findings), findings)
    return AnalysisResult(
        metadata=metadata,
        samples=samples,
        language=normalize_lang(lang),
        prepared=prepared,
        run_suitability=run_suitability,
        sensor_locations=sorted(label for label in location_labels(samples, metadata)[1] if label),
        test_run=TestRun(
            driving_segments=tuple(prepared.phase_segments),
            findings=findings,
            top_causes=tuple(cause for cause in top_causes if cause.is_actionable) or top_causes,
        ),
        loose_mounts=loose_mounts,
    )
