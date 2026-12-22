"""Stored runs as the HTTP API and the run export give them out."""

from __future__ import annotations

from collections.abc import Mapping

from vibesensor.common.json_types import JsonObject
from vibesensor.domain.locations import location_code_for_label
from vibesensor.domain.run_status import RunStatus
from vibesensor.history.exports import serialize_run_details_json
from vibesensor.history.helpers import strip_internal_fields
from vibesensor.history.records import StoredHistoryRun
from vibesensor.recording.raw_capture_quality import assess_raw_capture_loss_policy
from vibesensor.recording.run_metadata import run_metadata_to_json_object
from vibesensor.summary.analysis_metadata import report_analysis_metadata_from_mapping
from vibesensor.summary.fallback_reasons import (
    REPORT_FALLBACK_REASONS_METADATA_KEY,
    dedupe_report_fallback_reasons,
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


def _add_metadata_and_analysis(payload: JsonObject, run: StoredHistoryRun) -> None:
    metadata = run_metadata_to_json_object(run.metadata)
    if (finalization_stages := metadata.pop("finalization_stages", None)) is not None:
        payload["finalization_stages"] = finalization_stages
    payload["metadata"] = metadata
    if run.analysis is not None:
        payload["analysis"] = _project_analysis(run.analysis)


def project_history_run_record(run: StoredHistoryRun) -> JsonObject:
    """Project persisted analysis fields in a history run for API responses."""
    payload: JsonObject = {
        "run_id": run.run_id,
        "status": run.status.value,
        "sample_count": run.sample_count,
    }
    if run.error_message is not None:
        payload["error_message"] = run.error_message
    if run.lifecycle is not None:
        payload["lifecycle"] = run.lifecycle.to_json_object()
    if run.artifact_availability is not None:
        payload["artifact_availability"] = run.artifact_availability.to_json_object()
    if run.raw_capture_finalize is not None:
        payload["raw_capture_finalize"] = run.raw_capture_finalize.to_json_object()
    if run.raw_capture_manifest is not None:
        payload["raw_capture_quality"] = assess_raw_capture_loss_policy(
            run.raw_capture_manifest
        ).to_json_object()
    if fallback_reasons := _history_run_fallback_reasons(run):
        payload["fallback_reasons"] = list(fallback_reasons)
    _add_metadata_and_analysis(payload, run)
    return payload


def _apply_fallback_reasons(payload: JsonObject) -> None:
    analysis_metadata = payload.get("analysis_metadata")
    if not isinstance(analysis_metadata, dict):
        return
    reasons = derive_report_fallback_reasons(
        report_analysis_metadata_from_mapping(analysis_metadata)
    )
    projected_metadata = dict(analysis_metadata)
    if reasons:
        projected_metadata[REPORT_FALLBACK_REASONS_METADATA_KEY] = list(reasons)
    else:
        projected_metadata.pop(REPORT_FALLBACK_REASONS_METADATA_KEY, None)
    payload["analysis_metadata"] = projected_metadata


def _history_run_fallback_reasons(run: StoredHistoryRun) -> tuple[str, ...]:
    reasons: list[str] = []
    reasons.extend(finalization_stage_fallback_reasons(run.metadata.finalization_stages))
    if run.analysis is None:
        if run.lifecycle is not None and run.lifecycle.post_analysis in {"pending", "running"}:
            reasons.append("analysis_pending")
        elif run.status in {RunStatus.RECORDING, RunStatus.ANALYZING}:
            reasons.append("analysis_pending")
        elif run.status == RunStatus.ERROR or run.error_message:
            reasons.append("analysis_failed")
        elif run.lifecycle is not None and run.lifecycle.post_analysis == "degraded":
            reasons.append("analysis_failed")
    else:
        analysis_metadata = run.analysis.get("analysis_metadata")
        if isinstance(analysis_metadata, dict):
            reasons.extend(
                derive_report_fallback_reasons(
                    report_analysis_metadata_from_mapping(analysis_metadata)
                )
            )
    return tuple(dedupe_report_fallback_reasons(reasons))


def build_projected_run_details_json(
    run: StoredHistoryRun,
    sample_count: int,
    run_id: str,
) -> str:
    """Build the exported JSON metadata document as History serves the run."""
    payload = run.to_json_object()
    _add_metadata_and_analysis(payload, run)
    return serialize_run_details_json(
        payload,
        sample_count=sample_count,
        run_id=run_id,
    )
