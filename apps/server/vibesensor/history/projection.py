"""Stored runs as the HTTP API and the run export give them out."""

from __future__ import annotations

from collections.abc import Mapping

from vibesensor.common.json_types import JsonObject
from vibesensor.domain.locations import location_code_for_label
from vibesensor.domain.run_status import RunStatus
from vibesensor.history.exports import serialize_run_details_json
from vibesensor.history.helpers import strip_internal_fields
from vibesensor.history.records import StoredHistoryRun, artifact_states_json
from vibesensor.recording.raw_capture_quality import assess_raw_capture_loss_policy
from vibesensor.recording.run_metadata import run_metadata_to_json_object
from vibesensor.summary.fallback_reasons import (
    REPORT_FALLBACK_REASONS_METADATA_KEY,
    derive_report_fallback_reasons,
    finalization_stage_fallback_reasons,
)

__all__ = [
    "build_projected_run_details_json",
    "project_history_insights",
    "project_history_run_record",
]


def _project_analysis(analysis: Mapping[str, object]) -> JsonObject:
    """The stored *analysis* without internal keys, and with its current fallback reasons."""
    projected = strip_internal_fields(analysis)
    _apply_fallback_reasons(projected)
    metadata = projected.get("metadata")
    if isinstance(metadata, dict):
        projected["metadata"] = {
            key: value for key, value in metadata.items() if key != "finalization_stages"
        }
    return projected


def project_history_insights(analysis: Mapping[str, object]) -> JsonObject:
    projected = _project_analysis(analysis)
    _add_intensity_location_codes(projected)
    return projected


def _add_intensity_location_codes(payload: JsonObject) -> None:
    """Give each intensity row the location code History's heatmap places it by."""
    rows = payload.get("sensor_intensity_by_location")
    if not isinstance(rows, list):
        return
    payload["sensor_intensity_by_location"] = [
        {**row, "location_code": location_code_for_label(str(row.get("location") or ""))}
        if isinstance(row, dict)
        else row
        for row in rows
    ]


def _metadata_and_analysis(run: StoredHistoryRun) -> JsonObject:
    """The run's metadata, its finalization stages beside it, and its analysis."""
    metadata = run_metadata_to_json_object(run.metadata)
    finalization_stages = metadata.pop("finalization_stages", None)
    payload: JsonObject = {"metadata": metadata}
    if finalization_stages is not None:
        payload["finalization_stages"] = finalization_stages
    if run.analysis is not None:
        payload["analysis"] = _project_analysis(run.analysis)
    return payload


def project_history_run_record(run: StoredHistoryRun) -> JsonObject:
    """One run as ``GET /api/history/{run_id}`` returns it."""
    payload: JsonObject = {
        "run_id": run.run_id,
        "status": run.status.value,
        "sample_count": run.sample_count,
        **artifact_states_json(run.lifecycle, run.metadata.raw_capture_finalize),
        **_metadata_and_analysis(run),
    }
    if run.error_message is not None:
        payload["error_message"] = run.error_message
    if run.raw_capture_manifest is not None:
        payload["raw_capture_quality"] = assess_raw_capture_loss_policy(
            run.raw_capture_manifest
        ).to_json_object()
    if fallback_reasons := _run_fallback_reasons(run):
        payload["fallback_reasons"] = list(fallback_reasons)
    return payload


def _apply_fallback_reasons(payload: JsonObject) -> None:
    analysis_metadata = payload.get("analysis_metadata")
    if not isinstance(analysis_metadata, dict):
        return
    projected_metadata = dict(analysis_metadata)
    projected_metadata.pop(REPORT_FALLBACK_REASONS_METADATA_KEY, None)
    if reasons := derive_report_fallback_reasons(analysis_metadata):
        projected_metadata[REPORT_FALLBACK_REASONS_METADATA_KEY] = list(reasons)
    payload["analysis_metadata"] = projected_metadata


def _run_fallback_reasons(run: StoredHistoryRun) -> tuple[str, ...]:
    reasons: list[str] = [*finalization_stage_fallback_reasons(run.metadata.finalization_stages)]
    if run.analysis is not None:
        analysis_metadata = run.analysis.get("analysis_metadata")
        if isinstance(analysis_metadata, dict):
            reasons += derive_report_fallback_reasons(analysis_metadata)
    elif run.status in {RunStatus.RECORDING, RunStatus.ANALYZING}:
        reasons.append("analysis_pending")
    else:
        reasons.append("analysis_failed")
    return tuple(dict.fromkeys(reasons))


def build_projected_run_details_json(
    run: StoredHistoryRun,
    sample_count: int,
    run_id: str,
) -> str:
    """The export's run document: the stored run's row with its analysis as History serves it."""
    payload: JsonObject = {
        "run_id": run.run_id,
        "status": run.status.value,
        "start_time_utc": run.start_time_utc,
        "end_time_utc": run.end_time_utc,
        "created_at": run.created_at,
        **artifact_states_json(run.lifecycle, run.metadata.raw_capture_finalize),
        **_metadata_and_analysis(run),
    }
    if run.raw_capture_manifest is not None:
        payload["raw_capture_manifest"] = run.raw_capture_manifest.to_json_object()
    if run.analysis_corrupt:
        payload["analysis_corrupt"] = True
    for name, value in (
        ("error_message", run.error_message),
        ("analysis_started_at", run.analysis_started_at),
        ("analysis_completed_at", run.analysis_completed_at),
    ):
        if value is not None:
            payload[name] = value
    return serialize_run_details_json(
        payload,
        sample_count=sample_count,
        run_id=run_id,
    )
