"""Serialize a run's analysis into the stored analysis summary."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from vibesensor.analysis._sample_metrics import noise_baseline_db
from vibesensor.analysis.diagnosis.build import build_diagnosis
from vibesensor.analysis.likely_origin import most_likely_origin
from vibesensor.analysis.mount_tilt import loose_mount_warnings
from vibesensor.analysis.phase_segmentation import phase_summary
from vibesensor.analysis.signal_aggregation import (
    phase_speed_breakdown,
    sensor_intensity_by_location,
    speed_breakdown,
)
from vibesensor.analysis.speed_profile_helpers import speed_stats_by_phase
from vibesensor.common.json_utils import i18n_ref, payload_object_from_json
from vibesensor.common.time_utils import utc_now_iso
from vibesensor.domain.driving_segment import DrivingSegment
from vibesensor.domain.finding import Finding
from vibesensor.recording.run_metadata import run_metadata_to_json_object
from vibesensor.summary.contracts import (
    AnalysisSummary,
    PhaseSegmentSummaryResponse,
    PhaseTimelineEntryResponse,
)
from vibesensor.summary.finding_fields import finding_payload_from_domain
from vibesensor.summary.run_context_warning import build_summary_warnings

if TYPE_CHECKING:
    from vibesensor.analysis.run_analysis import AnalysisResult

__all__ = ["analysis_result_to_summary"]

# From this confidence a finding marks the driving phases it was heard in.
_PHASE_EVIDENCE_MIN_CONFIDENCE = 0.25


def analysis_result_to_summary(result: AnalysisResult) -> AnalysisSummary:
    """The stored summary of *result*: what History and the report read of the run."""
    metadata = result.metadata
    samples = result.samples
    prepared = result.prepared
    findings = result.test_run.findings
    return {
        "file_name": metadata.run_id,
        "run_id": metadata.run_id,
        "rows": len(samples),
        "duration_s": prepared.duration_s,
        "lang": result.language,
        "report_date": metadata.end_time_utc or utc_now_iso(),
        "start_time_utc": metadata.start_time_utc,
        "end_time_utc": metadata.end_time_utc,
        "sensor_model": metadata.sensor_model,
        "firmware_version": metadata.firmware_version,
        "raw_sample_rate_hz": metadata.raw_sample_rate_hz,
        "feature_interval_s": metadata.feature_interval_s,
        "fft_window_size_samples": metadata.fft_window_size_samples,
        "fft_window_type": metadata.fft_window_type,
        "peak_picker_method": metadata.peak_picker_method,
        "accel_scale_g_per_lsb": metadata.accel_scale_g_per_lsb,
        "incomplete_for_order_analysis": metadata.incomplete_for_order_analysis,
        "metadata": payload_object_from_json(run_metadata_to_json_object(metadata)),
        "warnings": [
            *build_summary_warnings(metadata),
            *loose_mount_warnings(result.loose_mounts),
        ],
        "speed_breakdown": (
            speed_breakdown(samples, prepared.drive_table) if prepared.speed_sufficient else []
        ),
        "phase_speed_breakdown": phase_speed_breakdown(samples, prepared.per_sample_phases),
        "phase_segments": [_phase_segment_payload(segment) for segment in prepared.phase_segments],
        "run_noise_baseline_db": noise_baseline_db(prepared.run_noise_baseline_g),
        "speed_breakdown_skipped_reason": (
            None
            if prepared.speed_sufficient
            else payload_object_from_json(
                i18n_ref("SPEED_DATA_MISSING_OR_INSUFFICIENT_SPEED_BINNED_AND")
            )
        ),
        "findings": [finding_payload_from_domain(finding) for finding in findings],
        "top_causes": [
            finding_payload_from_domain(finding) for finding in result.test_run.top_causes
        ],
        "most_likely_origin": most_likely_origin(
            [finding for finding in findings if not finding.is_reference]
        ),
        "diagnosis": build_diagnosis(
            test_run=result.test_run,
            samples=samples,
            drive_table=prepared.drive_table,
            metadata=metadata,
            sensor_count=len(result.sensor_locations),
            loose_locations=frozenset(mount.location for mount in result.loose_mounts),
        ),
        "phase_timeline": _phase_timeline(prepared.phase_segments, findings),
        "speed_stats": prepared.speed_stats,
        "speed_stats_by_phase": speed_stats_by_phase(samples, prepared.per_sample_phases),
        "phase_info": phase_summary(prepared.phase_segments),
        "sensor_locations": result.sensor_locations,
        "sensor_count_used": len(result.sensor_locations),
        "sensor_intensity_by_location": sensor_intensity_by_location(
            samples, metadata, prepared.per_sample_phases
        ),
        "run_suitability": result.run_suitability,
    }


def _phase_segment_payload(segment: DrivingSegment) -> PhaseSegmentSummaryResponse:
    return {
        "phase": segment.phase.value,
        "start_idx": segment.start_idx,
        "end_idx": segment.end_idx,
        "start_t_s": segment.start_t_s,
        "end_t_s": segment.end_t_s,
        "speed_min_kmh": segment.speed_min_kmh,
        "speed_max_kmh": segment.speed_max_kmh,
        "sample_count": segment.sample_count,
    }


def _phase_timeline(
    segments: Sequence[DrivingSegment], findings: Sequence[Finding]
) -> list[PhaseTimelineEntryResponse]:
    """The driving phases in time, each marked when a finding was heard in that phase."""
    heard_in = {
        phase
        for finding in findings
        if finding.is_diagnostic and finding.effective_confidence >= _PHASE_EVIDENCE_MIN_CONFIDENCE
        for phase in finding.phases_detected
    }
    return [
        {
            "phase": segment.phase.value,
            "start_t_s": segment.start_t_s,
            "end_t_s": segment.end_t_s,
            "speed_min_kmh": segment.speed_min_kmh,
            "speed_max_kmh": segment.speed_max_kmh,
            "has_fault_evidence": segment.phase in heard_in,
        }
        for segment in segments
    ]
