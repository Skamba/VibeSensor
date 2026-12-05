from __future__ import annotations

import logging
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.recording.test_metrics_log_helpers import (
    _started_snapshot,
    _started_snapshot_with_sample,
)
from vibesensor.history.history_db import HistoryDB


def test_stop_recording_continues_when_raw_capture_finalize_degrades(
    make_logger,
    history_db,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from vibesensor.recording.raw_capture_writer import RawCaptureFinalizeResult

    scheduled: list[str] = []
    logger = make_logger(history_db=history_db)
    snapshot = _started_snapshot_with_sample(logger)
    # Raw-capture fault injection is the narrow private seam needed to prove
    # recorder finalization behavior for degraded/late capture outcomes.
    logger.raw_capture = SimpleNamespace(
        finalize_run=lambda run_id, *, sensor_losses=None: RawCaptureFinalizeResult(
            status="timeout",
            error="raw capture finalize timed out",
            queue_depth=3,
        ),
        shutdown=lambda timeout_s=5.0: True,
        written_sample_count=0,
    )
    monkeypatch.setattr(logger.post_analysis, "schedule", scheduled.append)

    with caplog.at_level(logging.WARNING, logger="vibesensor.recording.recorder"):
        status = logger.stop_recording()

    assert status.enabled is False
    stored = history_db.get_run(snapshot.run_id)
    assert stored is not None
    assert stored.end_time_utc is not None
    metadata = stored.metadata
    # The stage-results write that ends the stop must keep the end time
    # finalize stored: post-analysis dates the run and its report from it.
    assert metadata.end_time_utc == stored.end_time_utc
    assert metadata.raw_capture_finalize is not None
    assert metadata.raw_capture_finalize.status == "timeout"
    assert metadata.raw_capture_finalize.queue_depth == 3
    assert metadata.raw_capture_finalize.error_summary == "raw capture finalize timed out"
    assert scheduled == []
    assert "raw_capture_finalize_degraded" in caplog.text


class _DelegatingHistoryDB:
    def __init__(self, repository) -> None:
        self._repository = repository

    def __getattr__(self, name: str):
        return getattr(self._repository, name)


class _FinalizeSkippedHistoryDB(_DelegatingHistoryDB):
    def finalize_run(
        self,
        run_id: str,
        end_time_utc: str,
        metadata=None,
    ) -> bool:
        return False


class _ZeroAppendHistoryDB(_DelegatingHistoryDB):
    def append_samples(self, run_id: str, samples) -> int:
        return 0


@pytest.mark.parametrize(
    ("history_db_factory", "raw_capture_status", "expected_statuses", "expected_resolve_reason"),
    [
        (
            lambda repository: repository,
            "completed",
            {
                "FlushPendingRowsStage": "skipped",
                "FinalizeRawCaptureStage": "ok",
                "FinalizePersistenceStage": "ok",
                "ResolvePostAnalysisCandidateStage": "ok",
            },
            "ready",
        ),
        (
            lambda repository: repository,
            "timeout",
            {
                "FlushPendingRowsStage": "skipped",
                "FinalizeRawCaptureStage": "degraded",
                "FinalizePersistenceStage": "ok",
                "ResolvePostAnalysisCandidateStage": "skipped",
            },
            "raw_capture_finalize_unsettled",
        ),
        (
            # Not queued yet (the writer's queue was full): the writer finalizes it
            # once there is room, and its late result queues the analysis.
            lambda repository: repository,
            "enqueue_timeout",
            {
                "FlushPendingRowsStage": "skipped",
                "FinalizeRawCaptureStage": "degraded",
                "FinalizePersistenceStage": "ok",
                "ResolvePostAnalysisCandidateStage": "skipped",
            },
            "raw_capture_finalize_unsettled",
        ),
        (
            _FinalizeSkippedHistoryDB,
            "completed",
            {
                "FlushPendingRowsStage": "skipped",
                "FinalizeRawCaptureStage": "ok",
                "FinalizePersistenceStage": "degraded",
                "ResolvePostAnalysisCandidateStage": "skipped",
            },
            "persistence_finalize_unsettled",
        ),
        (
            # The history run exists but holds no rows: it is still analysed, so
            # History records it with the "no samples" error.
            _ZeroAppendHistoryDB,
            "not_configured",
            {
                "FlushPendingRowsStage": "skipped",
                "FinalizeRawCaptureStage": "skipped",
                "FinalizePersistenceStage": "ok",
                "ResolvePostAnalysisCandidateStage": "ok",
            },
            "ready",
        ),
    ],
)
def test_stop_recording_persists_finalization_stages_in_history_metadata(
    make_logger,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    history_db_factory,
    raw_capture_status: str,
    expected_statuses: dict[str, str],
    expected_resolve_reason: str,
) -> None:
    from vibesensor.recording.raw_capture_writer import RawCaptureFinalizeResult

    history_db = HistoryDB(tmp_path / "history.db")
    logger = make_logger(history_db=history_db_factory(history_db))
    snapshot = _started_snapshot_with_sample(logger)
    logger.raw_capture = SimpleNamespace(
        finalize_run=lambda run_id, *, sensor_losses=None: RawCaptureFinalizeResult(
            status=raw_capture_status,
            error=("raw capture finalize timed out" if raw_capture_status == "timeout" else None),
            queue_depth=(3 if raw_capture_status == "timeout" else None),
        ),
        shutdown=lambda timeout_s=5.0: True,
        written_sample_count=0,
    )
    monkeypatch.setattr(logger.post_analysis, "schedule", lambda run_id: None)

    logger.stop_recording()

    stored_metadata = history_db.get_run_metadata(snapshot.run_id)
    assert stored_metadata is not None
    stage_by_name = {stage.stage_name: stage for stage in stored_metadata.finalization_stages}
    assert [stage.stage_name for stage in stored_metadata.finalization_stages] == list(
        expected_statuses,
    )
    assert {name: stage.status for name, stage in stage_by_name.items()} == expected_statuses
    assert (
        stage_by_name["ResolvePostAnalysisCandidateStage"].diagnostic_context["reason"]
        == expected_resolve_reason
    )
    assert stored_metadata.raw_capture_finalize is not None
    assert stored_metadata.raw_capture_finalize.status == raw_capture_status


@pytest.mark.parametrize("pending_status", ["timeout", "enqueue_timeout"])
def test_late_raw_capture_finalize_schedules_post_analysis_after_metadata_update(
    make_logger,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pending_status: str,
) -> None:
    from vibesensor.recording.raw_capture_writer import RawCaptureFinalizeResult

    history_db = HistoryDB(tmp_path / "history.db")
    scheduled: list[str] = []
    logger = make_logger(history_db=history_db)
    snapshot = _started_snapshot_with_sample(logger)
    # Raw-capture fault injection keeps the test on recorder finalization
    # behavior without running the asynchronous raw writer.
    logger.raw_capture = SimpleNamespace(
        finalize_run=lambda run_id, *, sensor_losses=None: RawCaptureFinalizeResult(
            status=pending_status,
            error="raw capture finalize timed out",
        ),
        shutdown=lambda timeout_s=5.0: True,
        written_sample_count=0,
    )
    monkeypatch.setattr(logger.post_analysis, "schedule", scheduled.append)

    logger.stop_recording()
    logger._handle_late_raw_capture_finalize_result(
        snapshot.run_id,
        RawCaptureFinalizeResult(status="completed"),
    )

    assert scheduled == [snapshot.run_id]
    stored_metadata = history_db.get_run_metadata(snapshot.run_id)
    assert stored_metadata is not None
    assert stored_metadata.raw_capture_finalize is not None
    assert stored_metadata.raw_capture_finalize.status == "completed"


def test_permanent_raw_capture_finalize_failure_schedules_with_degraded_metadata(
    make_logger,
    history_db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vibesensor.recording.raw_capture_writer import RawCaptureFinalizeResult

    scheduled: list[str] = []
    logger = make_logger(history_db=history_db)
    snapshot = _started_snapshot_with_sample(logger)
    # Raw-capture fault injection keeps the test focused on degraded metadata
    # and scheduling behavior instead of raw writer internals.
    logger.raw_capture = SimpleNamespace(
        finalize_run=lambda run_id, *, sensor_losses=None: RawCaptureFinalizeResult(
            status="failed",
            error="raw capture finalize failed",
            queue_depth=0,
        ),
        shutdown=lambda timeout_s=5.0: True,
        written_sample_count=0,
    )
    monkeypatch.setattr(logger.post_analysis, "schedule", scheduled.append)

    logger.stop_recording()

    metadata = history_db.get_run_metadata(snapshot.run_id)
    assert metadata is not None
    assert metadata.raw_capture_finalize is not None
    assert metadata.raw_capture_finalize.status == "failed"
    assert metadata.raw_capture_finalize.error_summary == "raw capture finalize failed"
    assert scheduled == [snapshot.run_id]


def test_stop_during_the_first_flush_create_run_still_finalizes_the_run(
    make_logger,
    history_db,
) -> None:
    """Stop that lands while the first flush is creating the history run.

    The flush thread creates the run outside the recorder lock; Stop then
    finds no created run and tries to create it too. The run must still be
    finalized and analysed, not left 'recording' (undeletable, never analysed).
    """
    row_written = threading.Event()
    release_flush = threading.Event()

    class _FlushPausesAfterCreate(_DelegatingHistoryDB):
        def create_run(self, *args, **kwargs) -> None:
            self._repository.create_run(*args, **kwargs)
            if threading.current_thread().name == "first-flush":
                row_written.set()
                release_flush.wait(timeout=5.0)

    logger = make_logger(history_db=_FlushPausesAfterCreate(history_db))
    scheduled: list[str] = []
    logger.post_analysis.schedule = scheduled.append
    snapshot = _started_snapshot(logger)
    flush = threading.Thread(
        target=logger._sample_flush.append_records,
        args=(snapshot.run_id, snapshot.start_time_utc, snapshot.start_mono_s),
        name="first-flush",
    )
    flush.start()
    try:
        assert row_written.wait(timeout=5.0)
        logger.stop_recording()
    finally:
        release_flush.set()
        flush.join(timeout=5.0)

    stored = history_db.get_run(snapshot.run_id)
    assert stored is not None
    assert stored.status == "analyzing"
    assert stored.end_time_utc is not None
    assert scheduled == [snapshot.run_id]
    assert logger.status().write_error is None


def test_a_run_whose_history_finalize_fails_is_recovered_for_analysis_on_the_next_start(
    make_logger,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlite3

    class _FinalizeFails(_DelegatingHistoryDB):
        def finalize_run(self, run_id: str, end_time_utc: str, metadata=None) -> bool:
            raise sqlite3.OperationalError("database or disk is full")

    history_db = HistoryDB(tmp_path / "history.db")
    logger = make_logger(history_db=_FinalizeFails(history_db))
    snapshot = _started_snapshot_with_sample(logger)
    scheduled: list[str] = []
    monkeypatch.setattr(logger.post_analysis, "schedule", scheduled.append)

    status = logger.stop_recording()

    assert status.enabled is False
    assert scheduled == []
    stored = history_db.get_run(snapshot.run_id)
    assert stored is not None
    assert stored.status == "recording"
    # The run keeps the record of why it was not analysed at Stop.
    stages = {stage.stage_name: stage for stage in stored.metadata.finalization_stages}
    assert stages["FinalizePersistenceStage"].status == "degraded"
    assert stages["FinalizePersistenceStage"].warnings == ("history_finalize_failed",)
    resolve = stages["ResolvePostAnalysisCandidateStage"]
    assert resolve.diagnostic_context["reason"] == "persistence_finalize_unsettled"

    # The next start finishes it from its saved samples, like a run cut off by power loss.
    assert history_db.recover_interrupted_runs() == [snapshot.run_id]
    recovered = history_db.get_run(snapshot.run_id)
    assert recovered is not None
    assert recovered.status == "analyzing"
    assert recovered.end_time_utc is not None
    assert recovered.metadata.interrupted is True
    assert recovered.metadata.finalization_stages == stored.metadata.finalization_stages
    history_db.close()


def test_a_raw_finalize_done_just_as_stop_stops_waiting_counts_as_finished(
    make_logger, history_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker finishes in the window between Stop's timed-out wait and its
    check of the request: Stop takes the result as its own, so analysis is
    scheduled once, after the run left "recording", with the finalize completed."""
    from vibesensor.recording import raw_capture_writer

    class _DoneJustAfterTheWaitTimesOut(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            # Return once the worker has set the event, reporting a timeout.
            super().wait(2.0)
            return False

    class _Request(raw_capture_writer._FinalizeRequest):
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)
            self.done = _DoneJustAfterTheWaitTimesOut()

    monkeypatch.setattr(raw_capture_writer, "_FinalizeRequest", _Request)
    logger = make_logger(history_db=history_db)
    run_id = _started_snapshot_with_sample(logger).run_id
    scheduled: list[tuple[str, str]] = []
    monkeypatch.setattr(
        logger.post_analysis,
        "schedule",
        lambda scheduled_id: scheduled.append(
            (scheduled_id, history_db.get_run(scheduled_id).status)
        ),
    )

    logger.stop_recording()

    assert len(scheduled) == 1
    assert scheduled[0][0] == run_id
    assert scheduled[0][1] != "recording"
    stored_metadata = history_db.get_run_metadata(run_id)
    assert stored_metadata is not None
    assert stored_metadata.raw_capture_finalize is not None
    assert stored_metadata.raw_capture_finalize.status == "completed"


def test_recording_on_a_write_disabled_db_writes_no_raw_capture(
    make_logger,
    tmp_path: Path,
) -> None:
    """The run is never stored there, so a waveform beside it would leak disk space.

    The recorder writes none at all: offering each chunk to the DB, which refuses
    it, would count every chunk as a raw-capture write error (health ``degraded``).
    """
    from test_support.history_db_lifecycle import create_corrupted_history_db

    from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector

    history_db = HistoryDB(create_corrupted_history_db(tmp_path))
    try:
        assert history_db.corruption_detected
        diagnostics = IngestDiagnosticsCollector()
        logger = make_logger(history_db=history_db, ingest_diagnostics=diagnostics)
        snapshot = _started_snapshot(logger)
        logger.raw_capture.capture_raw_samples(
            sensor_id="aabbccddee01",
            sample_rate_hz=800,
            t0_us=1_000_000,
            samples=np.zeros((200, 3), dtype=np.int16),
        )

        logger.stop_recording()

        assert logger.raw_capture.shutdown(timeout_s=5.0) is True
        assert not (tmp_path / "raw-runs" / snapshot.run_id).exists()
        assert diagnostics.raw_capture_snapshot().write_error_chunks == 0
    finally:
        history_db.close()
