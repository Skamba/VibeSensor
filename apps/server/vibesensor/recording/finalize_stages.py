"""Finish a stopped run: flush its last rows, close its raw capture and history record."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

from vibesensor.common.json_types import JsonObject
from vibesensor.common.structured_logging import log_extra
from vibesensor.recording.active_run import ActiveRun, RecordingStopReason
from vibesensor.recording.persistence_writer import RunPersistenceWriter
from vibesensor.recording.raw_capture import RawCaptureLossStats
from vibesensor.recording.raw_capture_writer import RunRawCaptureWriter
from vibesensor.recording.run_schema import (
    RunFinalizationStageResult,
    RunFinalizationStageStatus,
)

__all__ = ["FinalizedRun", "finalize_active_run"]

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FinalizedRun:
    end_time_utc: str
    ready_for_analysis: bool


@dataclass(slots=True)
class _Stage:
    """One finalize step; the step's code fills in how it went."""

    status: RunFinalizationStageStatus = "ok"
    artifacts: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    context: JsonObject = field(default_factory=dict)


def finalize_active_run(
    run: ActiveRun,
    *,
    stop_reason: RecordingStopReason,
    ingest_drop_losses: Mapping[str, RawCaptureLossStats],
    flush_pending_rows: Callable[[ActiveRun], bool],
    persistence: RunPersistenceWriter,
    raw_capture: RunRawCaptureWriter,
) -> FinalizedRun:
    """Flush, finalize raw capture and history, then decide whether to analyse the run.

    Each step is recorded as a ``RunFinalizationStageResult`` (persisted into the
    run metadata, where report/history fallback reasons read it) and logged once
    as a ``run_finalize_stage_result`` event. A step that raises is logged as
    ``failed`` and the exception propagates.
    """
    run_id = run.run_id
    results: list[RunFinalizationStageResult] = []

    @contextmanager
    def stage(name: str) -> Iterator[_Stage]:
        step = _Stage()
        start_s = time.monotonic()
        try:
            yield step
        except BaseException as exc:
            step = _Stage("failed", context={"run_id": run_id, "error_message": str(exc)})
            raise
        finally:
            result = RunFinalizationStageResult(
                stage_name=name,
                status=step.status,
                duration_ms=round((time.monotonic() - start_s) * 1000),
                artifacts_created=step.artifacts,
                warnings=step.warnings,
                diagnostic_context=step.context,
            )
            results.append(result)
            _log_stage(run_id, stop_reason, result)

    with stage("FlushPendingRowsStage") as step:
        if flush_pending_rows(run):
            step.artifacts = ("pending_rows_flushed",)
            step.context = {"run_id": run_id}
        else:
            step.status = "skipped"
            step.context = {"reason": "no_pending_flush"}
    end_time_utc = run.end_time_utc(time.monotonic())

    with stage("FinalizeRawCaptureStage") as step:
        capture = run.raw_capture = raw_capture.finalize_run(sensor_losses=ingest_drop_losses)
        if capture.status == "not_configured":
            step.status = "skipped"
        elif not capture.completed:
            step.status = "degraded"
            step.warnings = (capture.error or capture.status,)
        elif capture.manifest is not None:
            step.artifacts = ("raw_capture_manifest",)
        step.context = {
            "run_id": run_id,
            "raw_capture_status": capture.status,
            "queue_depth": capture.queue_depth,
            "sensor_loss_count": len(ingest_drop_losses),
        }

    with stage("FinalizePersistenceStage") as step:
        persisted = persistence.finalize_run(run, end_time_utc)
        if persisted:
            step.artifacts = ("history_run_finalized",)
        else:
            step.status = "degraded"
            step.warnings = ("history_finalize_failed",)
        step.context = {"run_id": run_id, "raw_capture_status": capture.status}

    with stage("ResolvePostAnalysisCandidateStage") as step:
        if capture.status == "timeout":
            # The writer finishes it later and the late result queues the analysis.
            reason = "raw_capture_finalize_unsettled"
        elif not persisted:
            reason = "persistence_finalize_unsettled"
        elif not run.writes.created:
            reason = "history_not_ready"
        else:
            # A run without samples is analysed too: post-analysis records it in
            # History with the error "No samples collected during run", so a run
            # that captured nothing is visible instead of silently discarded.
            reason = "ready"
        ready = reason == "ready"
        if ready:
            step.artifacts = ("post_analysis_candidate",)
        else:
            step.status = "skipped"
        step.context = {
            "run_id": run_id,
            "reason": reason,
            "history_run_created": run.writes.created,
            "written_sample_count": run.writes.samples_written,
            "raw_capture_status": capture.status,
            "persistence_finalized": persisted,
        }

    if not persistence.update_finalization_stages(run, tuple(results)):
        LOGGER.warning(
            "run_finalize_stage_results_persist_failed",
            extra=log_extra(
                event="run_finalize_stage_results_persist_failed",
                run_id=run_id,
                stop_reason=stop_reason,
                stage_count=len(results),
            ),
        )
    return FinalizedRun(end_time_utc=end_time_utc, ready_for_analysis=ready)


def _log_stage(
    run_id: str, stop_reason: RecordingStopReason, result: RunFinalizationStageResult
) -> None:
    LOGGER.log(
        logging.WARNING if result.status in {"degraded", "failed"} else logging.INFO,
        "Run finalize stage %s for run %s is %s",
        result.stage_name,
        run_id,
        result.status,
        extra=log_extra(
            event="run_finalize_stage_result",
            run_id=run_id,
            stop_reason=stop_reason,
            stage_name=result.stage_name,
            stage_status=result.status,
            duration_ms=result.duration_ms,
            artifacts_created=list(result.artifacts_created),
            warnings=list(result.warnings),
            diagnostic_context=result.diagnostic_context,
        ),
    )
