"""The recorder's flush loop: its tick rate, automatic stops and stuck ticks."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from test_support.recorder import started_run

from vibesensor.recording import recorder as recorder_module
from vibesensor.recording.recorder import RunRecorder


async def test_an_idle_tick_creates_no_run(make_logger, history_db) -> None:
    logger = make_logger(history_db=history_db)
    logger.registry.get("aabbccddee01").frames_total = 5

    await logger._run_tick()

    assert logger.status().enabled is False
    assert logger.status().run_id is None
    assert history_db.list_runs() == []


async def test_a_quiet_sensor_shows_while_recording_and_stops_the_run_after_a_minute(
    make_logger,
    history_db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sensor reconnecting over Wi-Fi can take longer than 15 s: the run waits a minute."""
    logger = make_logger(history_db=history_db)
    monkeypatch.setattr(logger.post_analysis, "schedule", lambda _run_id: None)
    run = started_run(logger)
    assert logger.status().no_data_timeout_s == 60.0
    # The sensor has gone quiet: the registry dropped it from the live set.
    monkeypatch.setattr(logger.registry, "active_sensor_ids", lambda: [])
    # Times sit clear of the 60 s boundary: start + 60.0 - start can round below 60.
    now_s = run.start_mono_s
    monkeypatch.setattr(recorder_module, "time", SimpleNamespace(monotonic=lambda: now_s))

    now_s = run.start_mono_s + 20.0
    quiet = logger.status()
    assert quiet.enabled is True
    assert quiet.no_data_s == 20.0

    now_s = run.start_mono_s + 59.5
    await logger._run_tick()
    assert logger.status().enabled is True
    assert logger.status().no_data_s == 59.5

    now_s = run.start_mono_s + 60.5
    await logger._run_tick()
    stopped = logger.status()
    assert stopped.enabled is False
    assert stopped.no_data_s is None
    assert stopped.last_stop_reason == "no_data_timeout"


async def test_a_run_stops_at_the_thirty_minute_limit(
    make_logger, history_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    logger = make_logger(history_db=history_db)
    monkeypatch.setattr(logger.post_analysis, "schedule", lambda _run_id: None)
    run = started_run(logger)
    now_s = run.start_mono_s + 30 * 60 + 1.0
    monkeypatch.setattr(recorder_module, "time", SimpleNamespace(monotonic=lambda: now_s))

    await logger._run_tick()

    status = logger.status()
    assert status.enabled is False
    assert status.last_stop_reason == "max_duration"
    assert logger.start_recording().last_stop_reason is None


class _StopLoop(BaseException):
    pass


async def _tick_starts(
    recorder: RunRecorder,
    monkeypatch: pytest.MonkeyPatch,
    work_s: list[float],
    *,
    stop_at_s: float,
) -> list[float]:
    """When each idle tick of a 4 Hz loop started; tick *i*'s work takes ``work_s[i]``.

    Only the loop's sleeps and the ticks' work advance the clock.
    """
    now_s = 0.0
    starts: list[float] = []

    def flush_tick() -> tuple[None, None]:
        nonlocal now_s
        starts.append(now_s)
        now_s += work_s[min(len(starts), len(work_s)) - 1]
        return None, None

    async def sleep(seconds: float) -> None:
        nonlocal now_s
        assert seconds >= 0.0
        now_s += seconds
        if now_s >= stop_at_s:
            raise _StopLoop

    monkeypatch.setattr(recorder, "flush_tick", flush_tick)
    monkeypatch.setattr(recorder_module, "time", SimpleNamespace(monotonic=lambda: now_s))
    monkeypatch.setattr(recorder_module.asyncio, "sleep", sleep)
    with pytest.raises(_StopLoop):
        await recorder.run()
    return starts


async def test_ticks_keep_the_configured_rate_whatever_their_own_work_takes(
    make_logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Sleeping a whole interval after 20 ms of work ticked at 3.7 Hz, not 4 Hz.
    recorder = make_logger(metrics_log_hz=4)
    starts = await _tick_starts(recorder, monkeypatch, [0.02], stop_at_s=60.0)

    assert len(starts) == 240
    assert starts[1:] == pytest.approx([0.25 * n for n in range(1, 240)])


async def test_an_overrunning_tick_resyncs_instead_of_bursting(
    make_logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Tick 2 runs 0.3 s (past the next deadline, by under an interval); tick 5 runs 1 s.
    work = [0.02, 0.3, 0.02, 0.02, 1.0, 0.02]
    starts = await _tick_starts(make_logger(metrics_log_hz=4), monkeypatch, work, stop_at_s=3.0)

    # A short overrun keeps the deadlines: the late tick runs at once, then on time.
    assert starts[:5] == pytest.approx([0.0, 0.25, 0.55, 0.75, 1.0])
    # A long one starts afresh from its end: no catching up on the ticks it missed.
    assert starts[5:] == pytest.approx([2.0, 2.25, 2.5, 2.75])


async def test_a_tick_stuck_on_the_db_is_reported_until_a_good_tick_clears_it(
    make_logger, history_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    logger = make_logger(history_db=history_db)
    monkeypatch.setattr(recorder_module, "_DB_THREAD_TIMEOUT_S", 0.05)
    db_released = threading.Event()

    def _stuck_flush_tick() -> tuple[None, None]:
        db_released.wait(1.0)
        return None, None

    monkeypatch.setattr(logger, "flush_tick", _stuck_flush_tick)
    try:
        await logger._run_tick()
    finally:
        db_released.set()
    assert logger.status().write_error == "metrics logger DB call timed out"

    monkeypatch.setattr(logger, "flush_tick", lambda: (None, None))
    await logger._run_tick()
    assert logger.status().write_error is None

    # A good tick clears only its own timeout, not a write that failed.
    logger._persistence.set_last_write_error("disk full")
    await logger._run_tick()
    assert logger.status().write_error == "disk full"
