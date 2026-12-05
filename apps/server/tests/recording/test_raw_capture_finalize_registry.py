from __future__ import annotations

import logging

import pytest

from vibesensor.recording.raw_capture_finalize_registry import RawCaptureFinalizeRegistry
from vibesensor.recording.raw_capture_writer import RawCaptureFinalizeResult
from vibesensor.recording.run_schema import RawCaptureFinalizeStatus


def test_raw_capture_finalize_registry_keeps_success_over_late_duplicate(
    caplog,
) -> None:
    registry = RawCaptureFinalizeRegistry(logger=logging.getLogger("test.raw.finalize"))

    with caplog.at_level(logging.WARNING, logger="test.raw.finalize"):
        first = registry.record_result("run-1", RawCaptureFinalizeResult(status="completed"))
        ignored = registry.record_late_result(
            "run-1",
            RawCaptureFinalizeResult(status="completed", error="late duplicate"),
        )

    assert first.status == "completed"
    assert ignored is None
    assert registry.finalize_for_run("run-1") == first
    assert not caplog.records


@pytest.mark.parametrize("pending_status", ["timeout", "enqueue_timeout"])
def test_raw_capture_finalize_registry_replaces_a_pending_finalize_with_its_late_result(
    pending_status: RawCaptureFinalizeStatus,
) -> None:
    """Stop stopped waiting for the finalize, or could not queue it; the writer runs it later."""
    registry = RawCaptureFinalizeRegistry(logger=logging.getLogger("test.raw.finalize"))

    timeout = registry.record_result(
        "run-2",
        RawCaptureFinalizeResult(status=pending_status, error="pending", queue_depth=2),
    )
    completed = registry.record_late_result(
        "run-2",
        RawCaptureFinalizeResult(status="completed", queue_depth=0),
    )

    assert timeout.status == pending_status
    assert completed is not None
    assert completed.status == "completed"
    assert registry.finalize_for_run("run-2") == completed


@pytest.mark.parametrize("settled_status", ["failed", "not_configured"])
def test_a_settled_finalize_takes_no_late_result(
    settled_status: RawCaptureFinalizeStatus,
) -> None:
    """A run whose finalize settled (it failed, or there was no capture) keeps that outcome."""
    registry = RawCaptureFinalizeRegistry(logger=logging.getLogger("test.raw.finalize"))
    settled = registry.record_result("run-3", RawCaptureFinalizeResult(status=settled_status))

    late = registry.record_late_result("run-3", RawCaptureFinalizeResult(status="completed"))

    assert late is None
    assert registry.finalize_for_run("run-3") == settled
