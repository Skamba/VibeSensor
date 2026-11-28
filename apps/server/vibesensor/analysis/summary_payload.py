"""Serialize diagnostics results into persisted analysis-summary payloads."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING

from vibesensor.analysis._sample_metrics import noise_baseline_db
from vibesensor.analysis._view_types import (
    PeakTableRowData,
    PhaseSpeedBreakdownRowData,
    SpeedBreakdownRowData,
)
from vibesensor.analysis.diagnosis import build_diagnosis
from vibesensor.analysis.mount_tilt import loose_mount_warnings
from vibesensor.analysis.phase_segmentation import PhaseSegment
from vibesensor.common.json_types import JsonValue
from vibesensor.common.json_utils import as_float_or_none as _as_float
from vibesensor.common.json_utils import i18n_ref, payload_object_from_json, payload_value_from_json
from vibesensor.common.time_utils import format_duration_mm_ss, utc_now_iso
from vibesensor.domain.driving_phase_summary import DrivingPhaseSummary
from vibesensor.domain.finding import Finding as DomainFinding
from vibesensor.domain.speed_profile_summary import SpeedProfileSummary
from vibesensor.domain.vibration_origin import VibrationOrigin
from vibesensor.recording.run_metadata import run_metadata_to_json_object
from vibesensor.summary.analysis_views import (
    PeakTableRow,
    PhaseSpeedBreakdownRow,
    SpeedBreakdownRow,
)
from vibesensor.summary.contracts import (
    AnalysisSummary,
    PhaseInfoResponse,
    PhaseSegmentSummaryResponse,
    SpeedStatsResponse,
    SuspectedVibrationOriginPayload,
)
from vibesensor.summary.data_quality_payload import AccelStatisticsLike, build_data_quality_dict
from vibesensor.summary.finding_fields import finding_payload_from_domain
from vibesensor.summary.location_intensity_payload import serialize_location_intensity_rows
from vibesensor.summary.origin_fields import build_origin_explanation
from vibesensor.summary.run_context_warning import build_summary_warnings
from vibesensor.summary.run_suitability_codec import run_suitability_payload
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


def _json_str(value: JsonValue | None) -> str | None:
    return value if isinstance(value, str) else None


def _json_int(value: JsonValue | None) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _speed_stats_payload(speed_stats: SpeedProfileSummary) -> SpeedStatsResponse:
    return {
        "min_kmh": speed_stats.min_kmh,
        "max_kmh": speed_stats.max_kmh,
        "mean_kmh": speed_stats.mean_kmh,
        "stddev_kmh": speed_stats.stddev_kmh,
        "range_kmh": speed_stats.range_kmh,
        "steady_speed": speed_stats.steady_speed,
        "sample_count": speed_stats.sample_count,
    }


def _phase_info_payload(phase_info: DrivingPhaseSummary) -> PhaseInfoResponse:
    return {
        "phase_counts": dict(phase_info.phase_counts),
        "phase_pcts": dict(phase_info.phase_pcts),
        "total_samples": phase_info.total_samples,
        "segment_count": phase_info.segment_count,
        "has_cruise": phase_info.has_cruise,
        "has_acceleration": phase_info.has_acceleration,
        "cruise_pct": phase_info.cruise_pct,
        "idle_pct": phase_info.idle_pct,
        "speed_unknown_pct": phase_info.speed_unknown_pct,
    }


def _origin_payload(origin: VibrationOrigin | None) -> SuspectedVibrationOriginPayload:
    if origin is None:
        return {
            "location": "unknown",
            "alternative_locations": [],
            "suspected_source": "unknown",
            "dominance_ratio": None,
            "weak_spatial_separation": True,
            "explanation": payload_value_from_json(i18n_ref("ORIGIN_NO_RANKED_FINDING_AVAILABLE")),
        }

    location = origin.summary_location
    source = str(origin.suspected_source)
    speed_band = origin.speed_band or ""
    dominant_phase = origin.dominant_phase or ""
    dominance = origin.hotspot.dominance_ratio if origin.hotspot else origin.dominance_ratio
    weak = origin.weak_spatial_separation

    return {
        "location": location,
        "alternative_locations": list(origin.alternative_locations),
        "suspected_source": source,
        "dominance_ratio": dominance,
        "weak_spatial_separation": weak,
        "speed_band": speed_band or None,
        "dominant_phase": dominant_phase or None,
        "explanation": payload_value_from_json(
            build_origin_explanation(
                source=source,
                speed_band=speed_band,
                location=location,
                dominance=dominance,
                weak=weak,
                dominant_phase=dominant_phase,
            ),
        ),
    }


def _phase_segments_payload(
    phase_segments: Sequence[PhaseSegment],
) -> list[PhaseSegmentSummaryResponse]:
    """Serialize phase segments to JSON-safe dicts."""
    return [
        {
            "phase": seg.phase.value,
            "start_idx": seg.start_idx,
            "end_idx": seg.end_idx,
            "start_t_s": (
                None
                if isinstance(seg.start_t_s, float) and math.isnan(seg.start_t_s)
                else seg.start_t_s
            ),
            "end_t_s": (
                None if isinstance(seg.end_t_s, float) and math.isnan(seg.end_t_s) else seg.end_t_s
            ),
            "speed_min_kmh": seg.speed_min_kmh,
            "speed_max_kmh": seg.speed_max_kmh,
            "sample_count": seg.sample_count,
        }
        for seg in phase_segments
    ]


def _speed_breakdown_payload(
    rows: Sequence[SpeedBreakdownRowData],
) -> list[SpeedBreakdownRow]:
    """Project speed-breakdown rows into their persisted summary payload shape."""
    payload_rows: list[SpeedBreakdownRow] = []
    for row in rows:
        payload: SpeedBreakdownRow = {
            "speed_range": row.speed_range,
            "count": row.count,
            "mean_vibration_strength_db": row.mean_vibration_strength_db,
            "max_vibration_strength_db": row.max_vibration_strength_db,
        }
        payload_rows.append(payload)
    return payload_rows


def _phase_speed_breakdown_payload(
    rows: Sequence[PhaseSpeedBreakdownRowData],
) -> list[PhaseSpeedBreakdownRow]:
    """Project per-phase speed breakdown rows into persisted summary payloads."""
    payload_rows: list[PhaseSpeedBreakdownRow] = []
    for row in rows:
        payload: PhaseSpeedBreakdownRow = {
            "phase": row.phase,
            "count": row.count,
            "mean_speed_kmh": row.mean_speed_kmh,
            "max_speed_kmh": row.max_speed_kmh,
            "mean_vibration_strength_db": row.mean_vibration_strength_db,
            "max_vibration_strength_db": row.max_vibration_strength_db,
        }
        payload_rows.append(payload)
    return payload_rows


def _peak_table_payload(
    rows: Sequence[PeakTableRowData],
) -> list[PeakTableRow]:
    """Project peak-table rows into persisted summary payload dictionaries."""
    payload_rows: list[PeakTableRow] = []
    for row in rows:
        payload: PeakTableRow = {
            "rank": row.rank,
            "frequency_hz": row.frequency_hz,
            "order_label": row.order_label,
            "max_intensity_db": row.max_intensity_db,
            "median_intensity_db": row.median_intensity_db,
            "p95_intensity_db": row.p95_intensity_db,
            "run_noise_baseline_db": row.run_noise_baseline_db,
            "median_vs_run_noise_ratio": row.median_vs_run_noise_ratio,
            "p95_vs_run_noise_ratio": row.p95_vs_run_noise_ratio,
            "strength_floor_db": row.strength_floor_db,
            "strength_db": row.strength_db,
            "presence_ratio": row.presence_ratio,
            "burstiness": row.burstiness,
            "persistence_score": row.persistence_score,
            "suspected_source": row.suspected_source,
            "peak_classification": row.peak_classification,
            "typical_speed_band": row.typical_speed_band,
        }
        payload_rows.append(payload)
    return payload_rows


def analysis_result_to_summary(result: AnalysisResult) -> AnalysisSummary:
    """Serialize an app-level diagnostics result at an explicit boundary."""
    metadata = run_metadata_to_json_object(result.metadata)
    prepared = result.prepared
    end_time_utc = _json_str(metadata.get("end_time_utc"))
    skipped_reason = prepared.speed_breakdown_skipped_reason
    return {
        "file_name": result.file_name,
        "run_id": prepared.run_id,
        "rows": len(result.samples),
        "duration_s": prepared.duration_s,
        "record_length": format_duration_mm_ss(prepared.duration_s),
        "lang": result.language,
        "report_date": utc_now_iso() if end_time_utc is None else end_time_utc,
        "start_time_utc": _json_str(metadata.get("start_time_utc")),
        "end_time_utc": end_time_utc,
        "sensor_model": _json_str(metadata.get("sensor_model")),
        "firmware_version": _json_str(metadata.get("firmware_version")),
        "raw_sample_rate_hz": prepared.raw_sample_rate_hz,
        "feature_interval_s": _as_float(metadata.get("feature_interval_s")),
        "fft_window_size_samples": _json_int(metadata.get("fft_window_size_samples")),
        "fft_window_type": _json_str(metadata.get("fft_window_type")),
        "peak_picker_method": _json_str(metadata.get("peak_picker_method")),
        "accel_scale_g_per_lsb": _as_float(metadata.get("accel_scale_g_per_lsb")),
        "incomplete_for_order_analysis": bool(metadata.get("incomplete_for_order_analysis")),
        "metadata": payload_object_from_json(metadata),
        "warnings": summary_warning_payloads(
            [
                *build_summary_warnings(
                    metadata,
                    reference_complete=result.metadata.reference_complete,
                ),
                *loose_mount_warnings(result.loose_mounts),
            ]
        ),
        "speed_breakdown": _speed_breakdown_payload(prepared.speed_breakdown),
        "phase_speed_breakdown": _phase_speed_breakdown_payload(prepared.phase_speed_breakdown),
        "phase_segments": _phase_segments_payload(prepared.phase_segments),
        "run_noise_baseline_db": noise_baseline_db(prepared.run_noise_baseline_g),
        "speed_breakdown_skipped_reason": (
            None if skipped_reason is None else payload_object_from_json(skipped_reason)
        ),
        "findings": [finding_payload_from_domain(finding) for finding in result.test_run.findings],
        "top_causes": [
            finding_payload_from_domain(finding) for finding in _serialized_top_causes(result)
        ],
        "most_likely_origin": _origin_payload(result.most_likely_origin),
        "diagnosis": build_diagnosis(
            test_run=result.test_run,
            samples=result.samples,
            drive_table=prepared.drive_table,
            metadata=result.metadata,
            sensor_count=len(result.sensor_locations),
            loose_locations=frozenset(mount.location for mount in result.loose_mounts),
        ),
        "phase_timeline": [
            {
                "phase": entry.phase.value,
                "start_t_s": entry.start_t_s,
                "end_t_s": entry.end_t_s,
                "speed_min_kmh": entry.speed_min_kmh,
                "speed_max_kmh": entry.speed_max_kmh,
                "has_fault_evidence": entry.has_fault_evidence,
            }
            for entry in result.phase_timeline
        ],
        "speed_stats": _speed_stats_payload(prepared.speed_stats),
        "speed_stats_by_phase": {
            key: _speed_stats_payload(value) for key, value in prepared.speed_stats_by_phase.items()
        },
        "phase_info": _phase_info_payload(prepared.phase_info),
        "sensor_locations": list(result.sensor_locations),
        "sensor_locations_connected_throughout": sorted(result.connected_locations),
        "sensor_count_used": len(result.sensor_locations),
        "sensor_intensity_by_location": serialize_location_intensity_rows(
            result.sensor_intensity_by_location
        ),
        "run_suitability": run_suitability_payload(result.run_suitability),
        "data_quality": build_data_quality_dict(
            result.samples,
            prepared.speed_values,
            prepared.speed_stats,
            prepared.speed_non_null_pct,
            result.accel_stats,
            _amp_metric_values(result.accel_stats),
        ),
        "plots": {"peaks_table": _peak_table_payload(result.peaks_table)},
    }
