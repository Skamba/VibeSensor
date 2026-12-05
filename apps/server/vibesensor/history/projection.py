"""Pure history projection helpers for HTTP and export boundaries."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import cast

from vibesensor.common.json_types import JsonObject
from vibesensor.domain.locations import location_code_for_label
from vibesensor.domain.run_status import RunStatus
from vibesensor.domain.test_run import TestRun
from vibesensor.domain.vibration_origin import VibrationOrigin
from vibesensor.history.exports import serialize_run_details_json
from vibesensor.history.helpers import strip_internal_fields
from vibesensor.history.records import StoredHistoryRun
from vibesensor.recording.raw_capture_quality import assess_raw_capture_loss_policy
from vibesensor.recording.run_metadata import (
    run_metadata_from_mapping,
    run_metadata_to_json_object,
)
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.summary.analysis_metadata import (
    report_analysis_metadata_from_mapping,
)
from vibesensor.summary.fallback_reasons import (
    REPORT_FALLBACK_REASONS_METADATA_KEY,
    dedupe_report_fallback_reasons,
    derive_report_fallback_reasons,
    finalization_stage_fallback_reasons,
)
from vibesensor.summary.finding_fields import finding_payload_from_domain
from vibesensor.summary.origin_fields import origin_payload
from vibesensor.summary.persisted_analysis import PersistedAnalysis
from vibesensor.summary.reconstruction import (
    test_run_from_persisted_analysis,
    test_run_from_summary,
)
from vibesensor.summary.run_suitability_codec import run_suitability_payload

__all__ = [
    "build_projected_run_details_json",
    "project_history_insights",
    "project_history_run_record",
]


def _has_projectable_report_payload(payload: Mapping[str, object]) -> bool:
    """Whether a stored analysis has the findings or top-cause lists a projection needs."""
    return isinstance(payload.get("findings"), list) or isinstance(payload.get("top_causes"), list)


def _project_analysis_mapping(
    analysis: Mapping[str, object],
    *,
    project_projectable: Callable[[], JsonObject],
) -> JsonObject:
    if _has_projectable_report_payload(analysis):
        return project_projectable()
    return cast(JsonObject, {key: value for key, value in analysis.items()})


def _project_persisted_history_analysis(
    analysis: PersistedAnalysis,
    *,
    strip_internal: bool,
) -> JsonObject:
    projected = _project_analysis_mapping(
        analysis,
        project_projectable=lambda: project_persisted_analysis(analysis)[0],
    )
    if strip_internal:
        projected = strip_internal_fields(projected)
    _apply_projected_analysis_fallback_reasons(projected)
    _remove_history_metadata_only_fields(projected)
    return projected


def project_history_insights(analysis: Mapping[str, object]) -> JsonObject:
    projected = _project_analysis_mapping(
        analysis,
        project_projectable=lambda: project_analysis_summary(cast(JsonObject, dict(analysis)))[0],
    )
    projected = strip_internal_fields(projected)
    _apply_projected_analysis_fallback_reasons(projected)
    _remove_history_metadata_only_fields(projected)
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


def _remove_history_metadata_only_fields(payload: JsonObject) -> None:
    metadata = payload.get("metadata")
    if isinstance(metadata, dict) and "finalization_stages" in metadata:
        payload["metadata"] = {
            key: value for key, value in metadata.items() if key != "finalization_stages"
        }


def _project_history_metadata(metadata: Mapping[str, object] | RunMetadata) -> JsonObject:
    if isinstance(metadata, RunMetadata):
        return run_metadata_to_json_object(metadata)
    return run_metadata_to_json_object(run_metadata_from_mapping(metadata))


def _apply_projected_run_fields(
    payload: JsonObject,
    *,
    metadata: Mapping[str, object] | RunMetadata,
    analysis: PersistedAnalysis | None,
    strip_internal_analysis: bool,
) -> JsonObject:
    metadata_payload = _project_history_metadata(metadata)
    if (finalization_stages := metadata_payload.pop("finalization_stages", None)) is not None:
        payload["finalization_stages"] = finalization_stages
    payload["metadata"] = metadata_payload
    if analysis is not None:
        payload["analysis"] = _project_persisted_history_analysis(
            analysis,
            strip_internal=strip_internal_analysis,
        )
    return payload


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
    return _apply_projected_run_fields(
        payload,
        metadata=run.metadata,
        analysis=run.analysis,
        strip_internal_analysis=True,
    )


def _apply_projected_analysis_fallback_reasons(payload: JsonObject) -> None:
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
    """Build the exported JSON metadata document with canonical projected analysis."""
    payload = run.to_json_object()
    payload = _apply_projected_run_fields(
        payload,
        metadata=run.metadata,
        analysis=run.analysis,
        strip_internal_analysis=True,
    )
    return serialize_run_details_json(
        payload,
        sample_count=sample_count,
        run_id=run_id,
    )


def _project_analysis_payload(
    analysis: Mapping[str, object],
    *,
    test_run: TestRun,
) -> JsonObject:
    projected: dict[str, object] = dict(analysis)
    projected["findings"] = [finding_payload_from_domain(f) for f in test_run.findings]
    projected["top_causes"] = [
        finding_payload_from_domain(f) for f in test_run.effective_top_causes()
    ]
    # The origin analysis wrote: from the ranked findings, not the primary alone.
    projected["most_likely_origin"] = origin_payload(
        VibrationOrigin.from_ranked_findings(
            tuple(finding for finding in test_run.findings if not finding.is_reference)
        )
    )
    projected["run_suitability"] = run_suitability_payload(test_run.suitability)
    return cast(JsonObject, projected)


def project_analysis_summary(analysis: JsonObject) -> tuple[JsonObject, TestRun]:
    """Reconstruct and re-serialize an outward analysis summary."""
    test_run = test_run_from_summary(analysis)
    return _project_analysis_payload(analysis, test_run=test_run), test_run


def project_persisted_analysis(
    analysis: PersistedAnalysis,
) -> tuple[JsonObject, TestRun]:
    """Reconstruct and re-serialize storage-owned persisted analysis."""
    test_run = test_run_from_persisted_analysis(analysis)
    return _project_analysis_payload(analysis, test_run=test_run), test_run
