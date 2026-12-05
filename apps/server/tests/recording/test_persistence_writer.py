"""RunPersistenceWriter over a real HistoryDB: retries, cooldown, drop accounting and
the late metadata updates (raw-capture outcome, finalization stages)."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from threading import RLock

import pytest
from test_support.history_db_lifecycle import make_run_metadata, run_samples
from test_support.obd_runtime import FakeClock

from vibesensor.history.history_db import HistoryDB
from vibesensor.recording.persistence_writer import (
    MAX_APPEND_RETRIES,
    MAX_HISTORY_CREATE_RETRIES,
    RETRY_COOLDOWN_BASE_S,
    RunPersistenceWriter,
)
from vibesensor.recording.run_schema import (
    RunFinalizationStageResult,
    RunMetadata,
    RunRawCaptureFinalize,
)
from vibesensor.recording.sensor_frame import SensorFrame
from vibesensor.recording.sensor_frame_fields import sensor_frame_from_mapping

_START = "2026-01-01T00:00:00Z"


class _FlakyHistoryDB(HistoryDB):
    """Real HistoryDB whose create/append fail a configurable number of times.

    Its metadata updates can be set to raise, or to find the run gone.
    """

    def __init__(self, path: Path, *, create_failures: int = 0, append_failures: int = 0):
        super().__init__(path)
        self.create_failures = create_failures
        self.append_failures = append_failures
        self.metadata_update_failure: Exception | None = None
        self.metadata_update_finds_no_run = False

    def update_run_metadata(self, run_id: str, metadata: RunMetadata) -> bool:
        if self.metadata_update_failure is not None:
            raise self.metadata_update_failure
        if self.metadata_update_finds_no_run:
            return False  # the run was deleted between the read and this write
        return super().update_run_metadata(run_id, metadata)

    def create_run(self, run_id, start_time_utc, metadata) -> None:
        if self.create_failures > 0:
            self.create_failures -= 1
            raise sqlite3.OperationalError("db locked")
        super().create_run(run_id, start_time_utc, metadata)

    def append_samples(self, run_id: str, samples: list[SensorFrame]) -> int:
        if self.append_failures > 0:
            self.append_failures -= 1
            raise sqlite3.OperationalError("disk full")
        return super().append_samples(run_id, samples)


def _rows(count: int) -> list[SensorFrame]:
    return [sensor_frame_from_mapping({"t_s": float(i)}) for i in range(count)]


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(now=100.0)


@pytest.fixture
def make_writer(tmp_path: Path, clock: FakeClock):
    dbs: list[HistoryDB] = []

    def _factory(**failures: int) -> tuple[RunPersistenceWriter, HistoryDB]:
        db = _FlakyHistoryDB(tmp_path / f"history-{len(dbs)}.db", **failures)
        dbs.append(db)
        writer = RunPersistenceWriter(
            lock=RLock(),
            history_db=db,
            persist_history_db_enabled=True,
            run_id_matches=lambda run_id: run_id in {"run-1", "run-2"},
            metadata_builder=lambda run_id, _start: make_run_metadata(run_id),
            monotonic=clock,
            sleep=lambda _s: None,
            logger_provider=lambda: logging.getLogger(__name__),
        )
        return writer, db

    yield _factory
    for db in dbs:
        db.close()


def test_successful_appends_persist_rows_and_count_no_drops(make_writer) -> None:
    writer, db = make_writer()

    result = writer.append_rows(run_id="run-1", start_time_utc=_START, rows=_rows(2))

    assert result.rows_written == 2
    assert len(run_samples(db, "run-1")) == 2
    snapshot = writer.status_snapshot()
    assert (snapshot.written_sample_count, snapshot.dropped_sample_count) == (2, 0)
    assert snapshot.write_error is None


def test_transient_append_failure_is_retried(make_writer) -> None:
    writer, db = make_writer(append_failures=MAX_APPEND_RETRIES - 1)

    result = writer.append_rows(run_id="run-1", start_time_utc=_START, rows=_rows(2))

    assert result.rows_written == 2
    assert len(run_samples(db, "run-1")) == 2
    assert writer.status_snapshot().dropped_sample_count == 0


def test_exhausted_append_retries_drop_rows_and_drops_accumulate_until_reset(
    make_writer,
) -> None:
    writer, db = make_writer(append_failures=10 * MAX_APPEND_RETRIES)

    for _ in range(3):
        result = writer.append_rows(run_id="run-1", start_time_utc=_START, rows=_rows(2))
        assert result.rows_written == 0

    snapshot = writer.status_snapshot()
    assert snapshot.dropped_sample_count == 6
    assert "append_samples failed" in str(snapshot.write_error)
    assert run_samples(db, "run-1") == []

    writer.reset()
    assert writer.status_snapshot().dropped_sample_count == 0


def test_exhausted_create_retries_drop_rows_until_the_cooldown_expires(
    make_writer,
    clock: FakeClock,
) -> None:
    writer, db = make_writer(create_failures=MAX_HISTORY_CREATE_RETRIES)

    # Within the retry budget every append retries create_run immediately.
    for _ in range(MAX_HISTORY_CREATE_RETRIES):
        writer.append_rows(run_id="run-1", start_time_utc=_START, rows=_rows(1))
    assert db.get_run("run-1") is None
    assert writer.status_snapshot().dropped_sample_count == MAX_HISTORY_CREATE_RETRIES

    # Budget exhausted: no retry before the cooldown, rows are dropped.
    clock.advance(RETRY_COOLDOWN_BASE_S - 0.1)
    assert (
        writer.append_rows(run_id="run-1", start_time_utc=_START, rows=_rows(3)).rows_written == 0
    )
    assert writer.status_snapshot().dropped_sample_count == MAX_HISTORY_CREATE_RETRIES + 3
    assert "create_run failed" in str(writer.status_snapshot().write_error)

    # After the cooldown the run is created and writes resume.
    clock.advance(0.2)
    result = writer.append_rows(run_id="run-1", start_time_utc=_START, rows=_rows(2))
    assert result.rows_written == 2
    assert db.get_run("run-1") is not None
    assert writer.status_snapshot().write_error is None


def test_reset_restarts_the_create_retry_budget_for_a_new_run(make_writer) -> None:
    writer, db = make_writer(create_failures=MAX_HISTORY_CREATE_RETRIES)
    for _ in range(MAX_HISTORY_CREATE_RETRIES):
        writer.append_rows(run_id="run-1", start_time_utc=_START, rows=_rows(1))

    writer.reset()
    result = writer.append_rows(run_id="run-2", start_time_utc=_START, rows=_rows(1))

    assert result.rows_written == 1
    assert db.get_run("run-2") is not None


_DEGRADED_RAW_CAPTURE = RunRawCaptureFinalize(
    status="timeout", queue_depth=3, error_summary="raw capture finalize timed out"
)
_STAGES = (
    RunFinalizationStageResult(stage_name="FinalizeRawCaptureStage", status="ok", duration_ms=4),
)


def test_a_late_raw_capture_outcome_is_stored_in_the_run_metadata(make_writer) -> None:
    writer, db = make_writer()
    writer.ensure_history_run("run-1", _START)

    assert writer.update_raw_capture_finalize("run-1", _DEGRADED_RAW_CAPTURE) is True

    metadata = db.get_run_metadata("run-1")
    assert metadata is not None
    assert metadata.raw_capture_finalize == _DEGRADED_RAW_CAPTURE
    assert writer.status_snapshot().write_error is None


@pytest.mark.parametrize(
    ("break_db", "write_error"),
    [
        pytest.param(
            None,
            "history metadata update failed: run run-1 metadata not found",
            id="run-never-stored",
        ),
        pytest.param(
            lambda db: setattr(db, "metadata_update_finds_no_run", True),
            "history metadata update skipped for missing run run-1",
            id="run-gone-mid-update",
        ),
        pytest.param(
            lambda db: setattr(db, "metadata_update_failure", sqlite3.OperationalError("locked")),
            "history metadata update failed: locked",
            id="db-error",
        ),
    ],
)
def test_a_late_raw_capture_outcome_that_cannot_be_stored_is_reported(
    make_writer, break_db, write_error: str
) -> None:
    writer, db = make_writer()
    if break_db is not None:
        writer.ensure_history_run("run-1", _START)
        break_db(db)

    assert writer.update_raw_capture_finalize("run-1", _DEGRADED_RAW_CAPTURE) is False
    assert writer.status_snapshot().write_error == write_error


def test_finalization_stages_are_stored_and_keep_the_stored_end_time(make_writer) -> None:
    writer, db = make_writer()
    writer.ensure_history_run("run-1", _START)
    assert writer.finalize_run("run-1", _START, "2026-01-01T00:05:00Z")

    assert writer.update_finalization_stage_results("run-1", _START, _STAGES) is True

    metadata = db.get_run_metadata("run-1")
    assert metadata is not None
    assert metadata.finalization_stages == _STAGES
    assert metadata.end_time_utc == "2026-01-01T00:05:00Z"


@pytest.mark.parametrize(
    ("break_db", "write_error"),
    [
        pytest.param(
            lambda db: setattr(db, "metadata_update_finds_no_run", True),
            "history finalization stage update skipped for missing run run-1",
            id="run-gone",
        ),
        pytest.param(
            lambda db: setattr(db, "metadata_update_failure", OSError("disk full")),
            "history finalization stage update failed: disk full",
            id="disk-error",
        ),
    ],
)
def test_finalization_stages_that_cannot_be_stored_are_reported(
    make_writer, break_db, write_error: str
) -> None:
    writer, db = make_writer()
    writer.ensure_history_run("run-1", _START)
    break_db(db)

    assert writer.update_finalization_stage_results("run-1", _START, _STAGES) is False
    assert writer.status_snapshot().write_error == write_error


def test_finalization_stages_of_a_run_never_stored_are_not_written(make_writer) -> None:
    writer, db = make_writer(create_failures=MAX_HISTORY_CREATE_RETRIES)
    writer.ensure_history_run("run-1", _START)

    assert writer.update_finalization_stage_results("run-1", _START, _STAGES) is False
    assert db.get_run_metadata("run-1") is None
