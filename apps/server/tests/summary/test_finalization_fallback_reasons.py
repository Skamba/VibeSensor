"""Why a report says it lacks raw evidence, from how the recorder finished the run."""

from __future__ import annotations

import pytest

from vibesensor.recording.run_schema import RunFinalizationStageResult
from vibesensor.summary.fallback_reasons import finalization_stage_fallback_reasons


def _stages(*, raw: tuple[str, str] | None, resolve: str) -> tuple[RunFinalizationStageResult, ...]:
    """The two stages the reasons come from, as ``finalize_stages`` records them."""
    stages = []
    if raw is not None:
        stage_status, raw_capture_status = raw
        stages.append(
            RunFinalizationStageResult(
                stage_name="FinalizeRawCaptureStage",
                status=stage_status,  # type: ignore[arg-type]
                duration_ms=3,
                diagnostic_context={"raw_capture_status": raw_capture_status},
            )
        )
    stages.append(
        RunFinalizationStageResult(
            stage_name="ResolvePostAnalysisCandidateStage",
            status="ok" if resolve == "ready" else "skipped",
            duration_ms=1,
            diagnostic_context={"reason": resolve},
        )
    )
    return tuple(stages)


@pytest.mark.parametrize(
    ("raw", "resolve", "reasons"),
    [
        pytest.param(("ok", "completed"), "ready", (), id="clean-finish"),
        pytest.param(
            ("skipped", "not_configured"), "ready", ("raw_capture_not_configured",), id="no-raw"
        ),
        pytest.param(
            ("degraded", "timeout"),
            "raw_capture_finalize_unsettled",
            ("raw_capture_finalize_timeout",),
            id="raw-timeout",
        ),
        pytest.param(
            ("degraded", "enqueue_timeout"),
            "ready",
            ("raw_capture_finalize_timeout",),
            id="raw-enqueue-timeout",
        ),
        pytest.param(
            ("degraded", "failed"), "ready", ("raw_capture_finalize_failed",), id="raw-failed"
        ),
        pytest.param(
            ("ok", "completed"),
            "persistence_finalize_unsettled",
            ("persistence_finalize_unsettled",),
            id="history-not-finished",
        ),
        pytest.param(
            ("ok", "completed"), "history_not_ready", ("history_not_ready",), id="not-ready"
        ),
        pytest.param(None, "no_active_run", (), id="no-run"),
    ],
)
def test_each_way_a_run_finished_badly_has_its_own_reason(
    raw: tuple[str, str] | None, resolve: str, reasons: tuple[str, ...]
) -> None:
    assert finalization_stage_fallback_reasons(_stages(raw=raw, resolve=resolve)) == reasons
