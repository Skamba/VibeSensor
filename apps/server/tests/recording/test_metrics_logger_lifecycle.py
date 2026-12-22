"""Starting, restarting and stopping a run with a real HistoryDB."""

from __future__ import annotations

import logging

import pytest
from test_support.persisted_analysis import make_persisted_analysis
from test_support.polling import wait_until
from test_support.recorder import started_run, started_run_with_sample
from test_support.synthetic_samples import live_metrics


def test_start_append_stop_produces_complete_run_in_db(
    make_logger, history_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "vibesensor.recording.recorder.build_post_analysis_summary",
        lambda _run: make_persisted_analysis(
            {"findings": [], "top_causes": [], "warnings": [], "score": 42, "analysis_metadata": {}}
        ),
    )
    logger = make_logger(history_db=history_db)

    run_id = started_run_with_sample(logger).run_id
    logger.stop_recording()

    def _status() -> str | None:
        run = history_db.get_run(run_id)
        return run.status.value if run is not None else None

    assert wait_until(lambda: _status() == "complete", timeout_s=3.0)
    stored = history_db.get_run(run_id).analysis
    assert stored is not None
    assert stored["score"] == 42


def test_run_lifecycle_events_and_what_the_status_keeps_of_a_stopped_run(
    make_logger,
    history_db,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = make_logger(history_db=history_db)
    monkeypatch.setattr(logger.post_analysis, "schedule", lambda _run_id: None)

    with caplog.at_level(logging.INFO, logger="vibesensor.recording.recorder"):
        first = started_run_with_sample(logger)
        second = started_run_with_sample(logger)
        stopped = logger.stop_recording()

    events = [record for record in caplog.records if record.message == "run_lifecycle"]
    assert [(e.run_action, e.run_id, getattr(e, "stop_reason", None)) for e in events] == [
        ("started", first.run_id, None),
        ("stopped", first.run_id, "restart"),
        ("started", second.run_id, None),
        ("stopped", second.run_id, "manual"),
    ]
    assert events[0].start_time_utc == events[1].start_time_utc == first.start_time_utc
    for stop_event in (events[1], events[3]):
        assert stop_event.samples_written == 1
        assert stop_event.samples_dropped == 0
        assert isinstance(stop_event.end_time_utc, str)

    # Until the next start, the status names the stopped run and keeps its sample count.
    assert stopped.run_id is None
    assert stopped.last_run_id == second.run_id
    assert stopped.samples_written == 1
    restarted = logger.start_recording()
    assert restarted.last_run_id is None
    assert restarted.samples_written == 0


@pytest.mark.parametrize("action", ["start_recording", "stop_recording"])
def test_run_transition_holds_lock_during_flush_and_finalize(
    make_logger, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """White-box: the final flush and finalize of the active run happen under the recorder lock."""
    logger = make_logger()
    logger.start_recording()
    logger.registry.get("aabbccddee01").frames_total = 1
    lock_owned: list[tuple[str, bool]] = []

    def note(step: str) -> bool:
        lock_owned.append((step, logger._lock._is_owned()))
        return True

    monkeypatch.setattr(logger._persistence, "append_rows", lambda _run, _rows: note("flush"))
    monkeypatch.setattr(logger._persistence, "finalize_run", lambda _run, _end: note("finalize"))

    getattr(logger, action)()

    assert lock_owned == [("flush", True), ("finalize", True)]


def test_start_recording_flushes_active_signal_buffers(make_logger) -> None:
    logger = make_logger()

    logger.start_recording()
    logger.start_recording()

    assert logger.processor.flush_calls == [("aabbccddee01", "recording run start")] * 2


def test_stop_recording_refreshes_recent_metrics_before_final_flush(
    make_logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    logger = make_logger()
    monkeypatch.setattr(logger.post_analysis, "schedule", lambda _run_id: None)
    started_run(logger)
    active = logger.registry.get("aabbccddee01")
    active.frames_total = 1
    active.latest_metrics = live_metrics(with_spectrum=False)
    compute_calls: list[tuple[str, int | None]] = []
    strengths_db: list[float | None] = []

    def compute_metrics(sensor_id: str, sample_rate_hz: int | None = None) -> None:
        compute_calls.append((sensor_id, sample_rate_hz))
        active.latest_metrics = live_metrics(strength_db=18.0)

    monkeypatch.setattr(logger.processor, "compute_metrics", compute_metrics)
    monkeypatch.setattr(
        logger._persistence,
        "append_rows",
        lambda _run, rows: strengths_db.extend(row.vibration_strength_db for row in rows),
    )

    logger.stop_recording()

    assert compute_calls == [("aabbccddee01", 800)]
    assert strengths_db == [18.0]
