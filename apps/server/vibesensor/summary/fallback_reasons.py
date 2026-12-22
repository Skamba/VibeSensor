"""Stable report/history fallback reason codes."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Final, Literal

from vibesensor.common.scalars import text_or_none

if TYPE_CHECKING:
    from vibesensor.recording.run_schema import RunFinalizationStageResult

__all__ = [
    "REPORT_FALLBACK_REASONS_METADATA_KEY",
    "ReportFallbackReason",
    "derive_report_fallback_reasons",
    "finalization_stage_fallback_reasons",
]

REPORT_FALLBACK_REASONS_METADATA_KEY: Final = "fallback_reasons"

type ReportFallbackReason = Literal[
    "raw_capture_not_configured",
    "raw_capture_loss_exceeded",
    "raw_capture_finalize_timeout",
    "raw_capture_finalize_failed",
    "raw_capture_finalize_unsettled",
    "persistence_finalize_unsettled",
    "history_not_ready",
    "analysis_pending",
    "analysis_failed",
    "legacy_summary_only",
]


def finalization_stage_fallback_reasons(
    finalization_stages: Iterable[RunFinalizationStageResult],
) -> tuple[ReportFallbackReason, ...]:
    stages = {stage.stage_name: stage for stage in finalization_stages}
    raw_stage = stages.get("FinalizeRawCaptureStage")
    resolve_stage = stages.get("ResolvePostAnalysisCandidateStage")
    raw_status = (
        text_or_none(raw_stage.diagnostic_context.get("raw_capture_status"))
        if raw_stage is not None
        else None
    )
    resolve_reason = (
        text_or_none(resolve_stage.diagnostic_context.get("reason"))
        if resolve_stage is not None
        else None
    )
    reasons: list[ReportFallbackReason] = []
    if resolve_reason == "persistence_finalize_unsettled":
        reasons.append("persistence_finalize_unsettled")
    if raw_status == "not_configured":
        reasons.append("raw_capture_not_configured")
    if resolve_reason == "raw_capture_finalize_unsettled" or (
        raw_stage is not None and raw_stage.status == "degraded"
    ):
        if raw_status in {"timeout", "enqueue_timeout"}:
            reasons.append("raw_capture_finalize_timeout")
        elif raw_status == "failed":
            reasons.append("raw_capture_finalize_failed")
        else:
            reasons.append("raw_capture_finalize_unsettled")
    if resolve_reason == "history_not_ready":
        reasons.append("history_not_ready")
    return tuple(reasons)


def derive_report_fallback_reasons(
    analysis_metadata: Mapping[str, object],
) -> tuple[ReportFallbackReason, ...]:
    """Return why an analysis could not use full raw-capture evidence."""
    reasons: list[ReportFallbackReason] = []
    if analysis_metadata.get("raw_capture_available") is False:
        reasons.append("raw_capture_not_configured")
    finalize_status = analysis_metadata.get("raw_capture_finalize_status")
    if finalize_status == "timeout":
        reasons.append("raw_capture_finalize_timeout")
    elif finalize_status == "failed":
        reasons.append("raw_capture_finalize_failed")
    if analysis_metadata.get("raw_capture_loss_policy_severity") == "fatal":
        reasons.append("raw_capture_loss_exceeded")
    capture_mode = analysis_metadata.get("raw_capture_mode")
    if capture_mode == "summary_only" or (
        capture_mode is None and not analysis_metadata.get("raw_backed_sample_count")
    ):
        reasons.append("legacy_summary_only")
    return tuple(reasons)
