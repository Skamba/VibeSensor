from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from vibesensor.recording import recorder as recorder_module
from vibesensor.recording.recorder import RunRecorder


class _StopLoop(BaseException):
    pass


async def _raise_stop_loop(_seconds: float) -> None:
    raise _StopLoop


@pytest.mark.asyncio
async def test_idle_runtime_tick_does_not_create_phantom_run(
    make_logger,
    history_db,
) -> None:
    logger = make_logger(history_db=history_db)
    active = logger.registry.get("aabbccddee01")
    assert active is not None
    active.frames_total = 5

    with pytest.raises(_StopLoop):
        await logger.run(sleep=_raise_stop_loop)

    status = logger.status()
    assert status.enabled is False
    assert status.run_id is None
    assert history_db.list_runs() == []


@pytest.mark.asyncio
async def test_a_quiet_sensor_shows_while_recording_and_stops_the_run_after_a_minute(
    make_logger,
    history_db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sensor reconnecting over Wi-Fi can take longer than 15 s: the run waits a minute."""
    logger = make_logger(history_db=history_db)
    monkeypatch.setattr(logger.post_analysis, "schedule", lambda _run_id: None)
    logger.start_recording()
    snapshot = logger._lifecycle.snapshot()
    assert snapshot is not None
    assert logger.status().no_data_timeout_s == 60.0
    # The sensor has gone quiet: the registry dropped it from the live set.
    monkeypatch.setattr(logger.registry, "active_sensor_ids", lambda: [])
    # One clock, set by the test, for the status and for the ticks' stop check.
    # Times sit clear of the 60 s boundary: start + 60.0 - start can round below 60.
    now_s = snapshot.start_mono_s
    monkeypatch.setattr(recorder_module, "time", SimpleNamespace(monotonic=lambda: now_s))
    logger._sample_flush._monotonic = lambda: now_s

    now_s = snapshot.start_mono_s + 20.0
    quiet = logger.status()
    assert quiet.enabled is True
    assert quiet.no_data_s == 20.0

    now_s = snapshot.start_mono_s + 59.5
    with pytest.raises(_StopLoop):
        await logger.run(sleep=_raise_stop_loop)
    assert logger.status().enabled is True
    assert logger.status().no_data_s == 59.5

    now_s = snapshot.start_mono_s + 60.5
    with pytest.raises(_StopLoop):
        await logger.run(sleep=_raise_stop_loop)
    stopped = logger.status()
    assert stopped.enabled is False
    assert stopped.no_data_s is None
    assert stopped.last_stop_reason == "no_data_timeout"


@pytest.mark.asyncio
async def test_runtime_auto_stops_a_run_at_the_thirty_minute_limit(
    make_logger,
    history_db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = make_logger(history_db=history_db)
    monkeypatch.setattr(logger.post_analysis, "schedule", lambda _run_id: None)
    started = logger.start_recording()
    snapshot = logger._lifecycle.snapshot()
    assert snapshot is not None
    logger._sample_flush._monotonic = lambda: snapshot.start_mono_s + 30 * 60 + 1.0

    with pytest.raises(_StopLoop):
        await logger.run(sleep=_raise_stop_loop)

    status = logger.status()
    assert started.enabled is True
    assert status.enabled is False
    assert status.last_stop_reason == "max_duration"


class _VirtualClock:
    """A monotonic clock that only the loop's sleeps and the ticks' work advance."""

    def __init__(self, *, stop_at_s: float) -> None:
        self.now_s = 0.0
        self.stop_at_s = stop_at_s

    def monotonic(self) -> float:
        return self.now_s

    async def sleep(self, seconds: float) -> None:
        assert seconds >= 0.0
        self.now_s += seconds
        if self.now_s >= self.stop_at_s:
            raise _StopLoop


async def _tick_starts(
    recorder: RunRecorder, clock: _VirtualClock, work_s: list[float]
) -> list[float]:
    """When each idle tick of a 4 Hz loop started; tick *i*'s work takes ``work_s[i]``."""
    starts: list[float] = []

    def flush_tick() -> tuple[None, None]:
        starts.append(clock.now_s)
        clock.now_s += work_s[min(len(starts), len(work_s)) - 1]
        return None, None

    recorder.flush_tick = flush_tick  # type: ignore[method-assign]
    with pytest.raises(_StopLoop):
        await recorder.run(monotonic=clock.monotonic, sleep=clock.sleep)
    return starts


@pytest.mark.asyncio
async def test_ticks_keep_the_configured_rate_whatever_their_own_work_takes(make_logger) -> None:
    # Sleeping a whole interval after 20 ms of work ticked at 3.7 Hz, not 4 Hz.
    recorder = make_logger(metrics_log_hz=4)
    starts = await _tick_starts(recorder, _VirtualClock(stop_at_s=60.0), [0.02])

    assert len(starts) == 240
    assert starts[1:] == pytest.approx([0.25 * n for n in range(1, 240)])


@pytest.mark.asyncio
async def test_an_overrunning_tick_resyncs_instead_of_bursting(make_logger) -> None:
    # Tick 2 runs 0.3 s (past the next deadline, by under an interval); tick 5 runs 1 s.
    work = [0.02, 0.3, 0.02, 0.02, 1.0, 0.02]
    starts = await _tick_starts(make_logger(metrics_log_hz=4), _VirtualClock(stop_at_s=3.0), work)

    # A short overrun keeps the deadlines: the late tick runs at once, then on time.
    assert starts[:5] == pytest.approx([0.0, 0.25, 0.55, 0.75, 1.0])
    # A long one starts afresh from its end: no catching up on the ticks it missed.
    assert starts[5:] == pytest.approx([2.0, 2.25, 2.5, 2.75])


def test_next_tick_deadline() -> None:
    deadline = recorder_module.next_tick_deadline
    assert deadline(10.0, 0.25, 10.02) == 10.25
    assert deadline(10.0, 0.25, 10.4) == 10.25
    assert deadline(10.0, 0.25, 10.5) == 10.25
    assert deadline(10.0, 0.25, 10.6) == 10.6


@pytest.mark.asyncio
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
