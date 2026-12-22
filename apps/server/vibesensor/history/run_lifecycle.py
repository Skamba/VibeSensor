"""Canonical derived lifecycle model for persisted runs and artifact readiness."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from vibesensor.common.json_types import JsonObject
from vibesensor.domain.run_status import RunStatus
from vibesensor.recording.run_schema import RunRawCaptureFinalize

__all__ = [
    "ArtifactLifecycleState",
    "PostAnalysisLifecycleState",
    "ReportLifecycleState",
    "RunArtifactLifecycle",
    "RunLifecycleStage",
    "derive_run_artifact_lifecycle",
]

# The HTTP API's states. A stored run is never "running": the database does not
# record when its analysis starts working.
type RunLifecycleStage = Literal[
    "recording",
    "post_analysis_pending",
    "post_analysis_running",
    "post_analysis_ready",
    "post_analysis_degraded",
]
type ArtifactLifecycleState = Literal["not_recorded", "pending", "ready", "degraded", "missing"]
type PostAnalysisLifecycleState = Literal["pending", "running", "ready", "degraded"]
type ReportLifecycleState = Literal["pending", "ready", "degraded"]


@dataclass(frozen=True, slots=True)
class RunArtifactLifecycle:
    """Derived run stage plus explicit artifact/report readiness states."""

    stage: RunLifecycleStage
    raw_capture: ArtifactLifecycleState
    post_analysis: PostAnalysisLifecycleState
    report: ReportLifecycleState

    def to_json_object(self) -> JsonObject:
        return {
            "stage": self.stage,
            "raw_capture": self.raw_capture,
            "post_analysis": self.post_analysis,
            "report": self.report,
        }


def derive_run_artifact_lifecycle(
    *,
    status: RunStatus,
    has_raw_capture_manifest: bool,
    raw_capture_artifacts_present: bool,
    raw_capture_finalize: RunRawCaptureFinalize | None,
    has_analysis: bool,
    analysis_corrupt: bool,
) -> RunArtifactLifecycle:
    """Derive the lifecycle of a stored run from its row and its files."""
    analysis: Literal["pending", "ready", "degraded"]
    stage: RunLifecycleStage
    if has_analysis and not analysis_corrupt:
        analysis, stage = "ready", "post_analysis_ready"
    elif status in {RunStatus.RECORDING, RunStatus.ANALYZING}:
        analysis, stage = "pending", "post_analysis_pending"
    else:
        analysis, stage = "degraded", "post_analysis_degraded"

    raw_capture: ArtifactLifecycleState
    if has_raw_capture_manifest:
        raw_capture = "ready" if raw_capture_artifacts_present else "missing"
    elif raw_capture_finalize is not None:
        raw_capture = "degraded" if raw_capture_finalize.degraded else "not_recorded"
    else:
        raw_capture = "pending" if status == RunStatus.RECORDING else "not_recorded"

    return RunArtifactLifecycle(
        stage="recording" if status == RunStatus.RECORDING else stage,
        raw_capture=raw_capture,
        post_analysis=analysis,
        report=analysis,
    )
