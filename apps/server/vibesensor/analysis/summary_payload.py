"""Serialize diagnostics results into persisted analysis-summary payloads."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vibesensor.analysis._sample_metrics import noise_baseline_db
from vibesensor.analysis.diagnosis import build_diagnosis
from vibesensor.analysis.mount_tilt import loose_mount_warnings
from vibesensor.common.time_utils import utc_now_iso
from vibesensor.domain.finding import Finding as DomainFinding
from vibesensor.recording.run_metadata import run_metadata_to_json_object
from vibesensor.summary.builder import AnalysisSummaryBuildContext, build_analysis_summary
from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.data_quality_payload import AccelStatisticsLike
from vibesensor.summary.plots_payload import serialize_peak_table
from vibesensor.summary.run_context_warning import (
    build_summary_warnings,
)
from vibesensor.summary.warning_fields import summary_warning_payloads

if TYPE_CHECKING:
    from vibesensor.analysis.run_analysis import AnalysisResult

__all__ = ["analysis_result_to_summary"]


def _amp_metric_values(accel_stats: AccelStatisticsLike) -> list[float]:
    raw_values = accel_stats.get("amp_metric_values")
    if not isinstance(raw_values, list):
        return []
    return [float(value) for value in raw_values if isinstance(value, (int, float))]


def _serialized_top_causes(result: AnalysisResult) -> tuple[DomainFinding, ...]:
    actionable = tuple(
        finding
        for finding in result.test_run.top_causes
        if not finding.is_reference and finding.is_actionable
    )
    if actionable:
        return actionable
    return tuple(finding for finding in result.test_run.top_causes if not finding.is_reference)


def analysis_result_to_summary(result: AnalysisResult) -> AnalysisSummary:
    """Serialize an app-level diagnostics result at an explicit boundary."""
    metadata = run_metadata_to_json_object(result.metadata)
    summary = build_analysis_summary(
        AnalysisSummaryBuildContext(
            file_name=result.file_name,
            run_id=result.prepared.run_id,
            samples=result.samples,
            duration_s=result.prepared.duration_s,
            language=result.language,
            metadata=metadata,
            raw_sample_rate_hz=result.prepared.raw_sample_rate_hz,
            speed_breakdown=result.prepared.speed_breakdown,
            phase_speed_breakdown=result.prepared.phase_speed_breakdown,
            phase_segments=result.prepared.phase_segments,
            run_noise_baseline_db=noise_baseline_db(result.prepared.run_noise_baseline_g),
            speed_breakdown_skipped_reason=result.prepared.speed_breakdown_skipped_reason,
            findings=result.test_run.findings,
            top_causes=_serialized_top_causes(result),
            most_likely_origin=result.most_likely_origin,
            phase_timeline=list(result.phase_timeline),
            speed_stats=result.prepared.speed_stats,
            speed_stats_by_phase=dict(result.prepared.speed_stats_by_phase),
            phase_info=result.prepared.phase_info,
            sensor_locations=list(result.sensor_locations),
            connected_locations=set(result.connected_locations),
            sensor_intensity_by_location=list(result.sensor_intensity_by_location),
            run_suitability=result.run_suitability,
            speed_values=result.prepared.speed_values,
            speed_non_null_pct=result.prepared.speed_non_null_pct,
            accel_stats=result.accel_stats,
            amp_metric_values=_amp_metric_values(result.accel_stats),
            diagnosis=build_diagnosis(
                test_run=result.test_run,
                samples=result.samples,
                drive_table=result.prepared.drive_table,
                metadata=result.metadata,
                sensor_count=len(result.sensor_locations),
                loose_locations=frozenset(mount.location for mount in result.loose_mounts),
            ),
        )
    )
    summary["warnings"] = summary_warning_payloads(
        [
            *build_summary_warnings(
                metadata,
                reference_complete=result.metadata.reference_complete,
            ),
            *loose_mount_warnings(result.loose_mounts),
        ]
    )
    report_date = metadata.get("end_time_utc")
    summary["report_date"] = report_date if isinstance(report_date, str) else utc_now_iso()
    summary["plots"] = {"peaks_table": serialize_peak_table(result.peaks_table)}
    return summary
