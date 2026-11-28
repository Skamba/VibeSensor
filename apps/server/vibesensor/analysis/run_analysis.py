"""Diagnostics analysis of one recorded run."""

from __future__ import annotations

from dataclasses import dataclass

from vibesensor.analysis._run_input import DiagnosticsRunInput
from vibesensor.analysis._types import AccelStatistics
from vibesensor.analysis._validation import validate_required_strength_metrics
from vibesensor.analysis._view_types import PeakTableRowData
from vibesensor.analysis.felt_ranking import rank_by_felt
from vibesensor.analysis.findings import build_findings
from vibesensor.analysis.mount_tilt import LooseMount, find_loose_mounts
from vibesensor.analysis.peaks.table import (
    annotate_peak_rows_with_order_labels,
    top_peaks_table_rows,
)
from vibesensor.analysis.run_analysis_projection import (
    build_domain_driving_segments,
    build_phase_timeline,
    build_sensor_analysis,
)
from vibesensor.analysis.run_data_preparation import PreparedRunData, prepare_run_data
from vibesensor.analysis.speed_profile_helpers import run_speed_source, speed_typed_in
from vibesensor.analysis.statistics import (
    compute_accel_statistics,
    compute_frame_integrity_counts,
)
from vibesensor.analysis.top_cause_selection import select_top_causes
from vibesensor.domain.diagnostic_case import DiagnosticCase, Symptom
from vibesensor.domain.driving_segment import DrivingPhaseInterval
from vibesensor.domain.finding import Finding as DomainFinding
from vibesensor.domain.location_hotspot import LocationIntensitySummary
from vibesensor.domain.run_capture import RunCapture, RunSetup
from vibesensor.domain.run_suitability import RunSuitability
from vibesensor.domain.sensor import Sensor
from vibesensor.domain.speed_source import SpeedSource
from vibesensor.domain.test_run import TestRun
from vibesensor.domain.vibration_origin import VibrationOrigin
from vibesensor.recording.run_capture_codec import configuration_snapshot_from_run_metadata
from vibesensor.recording.run_projection import car_from_run_metadata
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sample_columns import SampleColumns
from vibesensor.report.i18n import normalize_lang
from vibesensor.settings.analysis_settings_codec import analysis_settings_snapshot_items

__all__ = ["AnalysisResult", "analyze_run"]


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """App-level analysis result for a completed run."""

    file_name: str
    metadata: RunMetadata
    samples: SampleColumns
    language: str
    prepared: PreparedRunData
    accel_stats: AccelStatistics
    run_suitability: RunSuitability
    most_likely_origin: VibrationOrigin | None
    phase_timeline: tuple[DrivingPhaseInterval, ...]
    sensor_locations: tuple[str, ...]
    connected_locations: frozenset[str]
    sensor_intensity_by_location: tuple[LocationIntensitySummary, ...]
    peaks_table: list[PeakTableRowData]
    test_run: TestRun
    diagnostic_case: DiagnosticCase
    # Sensors whose gravity reading turned on its own (``mount_tilt.py``).
    loose_mounts: tuple[LooseMount, ...]


def _final_top_causes(
    domain_findings: tuple[DomainFinding, ...],
    domain_top_causes: tuple[DomainFinding, ...],
) -> tuple[DomainFinding, ...]:
    if not domain_top_causes:
        return ()
    top_causes_by_id = {
        finding.finding_id: finding for finding in domain_top_causes if finding.finding_id
    }
    if top_causes_by_id:
        return tuple(
            top_causes_by_id[finding.finding_id]
            for finding in domain_findings
            if finding.finding_id in top_causes_by_id
        )
    domain_findings_set = set(domain_findings)
    return tuple(finding for finding in domain_top_causes if finding in domain_findings_set)


def analyze_run(
    run: DiagnosticsRunInput,
    *,
    file_name: str = "run",
    lang: str | None = None,
) -> AnalysisResult:
    """Run the full diagnostics pipeline on one run."""

    metadata = run.context
    samples = run.samples
    language = normalize_lang(lang)
    validate_required_strength_metrics(samples)
    prepared = prepare_run_data(metadata, samples, run.peaks)
    accel_stats = compute_accel_statistics(samples, metadata.sensor_model)

    sensor_locations, connected_locations, sensor_intensity_by_location = build_sensor_analysis(
        samples=samples,
        per_sample_phases=list(prepared.per_sample_phases),
        metadata=metadata,
    )
    sensor_ids = {client_id for client_id in samples.clients()[1] if client_id}
    total_dropped, total_overflow = compute_frame_integrity_counts(samples)
    loose_mounts = find_loose_mounts(samples, run.window_means, metadata=metadata)
    run_suitability = RunSuitability.evaluate(
        steady_speed=prepared.is_steady_speed,
        speed_sufficient=prepared.speed_sufficient,
        manual_speed=speed_typed_in(run_speed_source(samples)),
        sensor_count=len(sensor_ids),
        reference_complete=metadata.reference_complete,
        sat_count=accel_stats["sat_count"],
        total_dropped=total_dropped,
        total_overflow=total_overflow,
    ).with_loose_mounts(len(loose_mounts))

    findings = build_findings(metadata, samples, prepared, lang=language)
    phase_timeline = build_phase_timeline(prepared.phase_segments, findings, min_confidence=0.25)
    peaks_table = annotate_peak_rows_with_order_labels(
        top_peaks_table_rows(
            prepared.drive_table,
            run_noise_baseline_g=prepared.run_noise_baseline_g,
        ),
        findings,
    )
    test_run = TestRun(
        capture=RunCapture(
            run_id=prepared.run_id,
            setup=RunSetup(
                sensors=(Sensor.from_location_codes(sensor_locations) if sensor_locations else ()),
                speed_source=SpeedSource(),
                configuration_snapshot=configuration_snapshot_from_run_metadata(metadata),
            ),
            analysis_settings=analysis_settings_snapshot_items(metadata.analysis_settings),
            sample_count=len(samples),
            duration_s=prepared.duration_s,
        ),
        driving_segments=build_domain_driving_segments(prepared.phase_segments),
        findings=findings,
        # Ranked by what the driver feels where a cabin or trunk sensor measured.
        top_causes=rank_by_felt(
            _final_top_causes(findings, select_top_causes(findings)),
            findings,
        ),
        speed_profile=prepared.speed_profile if prepared.speed_values else None,
        suitability=run_suitability,
    )
    diagnostic_case = DiagnosticCase.start(
        car=car_from_run_metadata(metadata),
        symptoms=(metadata.symptom or Symptom.unspecified(),),
    ).add_run(test_run)
    return AnalysisResult(
        file_name=file_name,
        metadata=metadata,
        samples=samples,
        language=language,
        prepared=prepared,
        accel_stats=accel_stats,
        run_suitability=run_suitability,
        most_likely_origin=VibrationOrigin.from_ranked_findings(
            tuple(finding for finding in findings if not finding.is_reference)
        ),
        phase_timeline=tuple(phase_timeline),
        sensor_locations=tuple(sensor_locations),
        connected_locations=frozenset(connected_locations),
        sensor_intensity_by_location=tuple(sensor_intensity_by_location),
        peaks_table=peaks_table,
        test_run=test_run,
        diagnostic_case=diagnostic_case,
        loose_mounts=loose_mounts,
    )
