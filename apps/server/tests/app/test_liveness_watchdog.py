"""The in-process liveness watchdog: stalled counters end the process, moving ones do not."""

from __future__ import annotations

import asyncio
import threading

import pytest

from vibesensor.app.liveness_watchdog import LivenessWatchdog, LoopHeartbeat


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _watchdog(counters: dict[str, int], clock: _Clock, exits: list[str]) -> LivenessWatchdog:
    return LivenessWatchdog(
        signals={name: (lambda name=name: counters[name]) for name in counters},
        exit_process=exits.append,
        stall_timeout_s=60.0,
        check_interval_s=5.0,
        monotonic=clock,
    )


def test_advancing_counters_are_never_stalled() -> None:
    counters = {"loop": 0, "processing": 0}
    clock = _Clock()
    watchdog = _watchdog(counters, clock, [])

    for _ in range(100):
        clock.now += 5.0
        counters["loop"] += 1
        counters["processing"] += 1
        assert watchdog.stalled_signal() is None


def test_counter_that_stands_still_for_the_timeout_is_reported() -> None:
    counters = {"loop": 0, "processing": 0}
    clock = _Clock()
    watchdog = _watchdog(counters, clock, [])
    results = []

    for _ in range(13):
        results.append(watchdog.stalled_signal())
        clock.now += 5.0
        counters["loop"] += 1  # the event loop turns, processing is stuck

    # First seen at t=0; still for 60 s at the check at t=60, the 13th.
    assert results == [None] * 12 + ["processing"]


def test_counter_that_moves_again_before_the_timeout_gets_a_fresh_one() -> None:
    counters = {"loop": 0}
    clock = _Clock()
    watchdog = _watchdog(counters, clock, [])

    for step in range(30):
        clock.now += 5.0
        if step % 10 == 9:  # every 50 s
            counters["loop"] += 1
        assert watchdog.stalled_signal() is None


def test_a_late_check_means_the_process_was_paused_not_hung() -> None:
    counters = {"loop": 0}
    clock = _Clock()
    watchdog = _watchdog(counters, clock, [])
    assert watchdog.stalled_signal() is None

    clock.now += 3600.0  # the machine was suspended; nothing ran, the watchdog included
    assert watchdog.stalled_signal() is None

    clock.now += 5.0
    assert watchdog.stalled_signal() is None


def test_a_check_over_three_intervals_late_is_a_pause_even_when_shorter_than_the_timeout() -> None:
    counters = {"loop": 0}
    clock = _Clock()
    watchdog = _watchdog(counters, clock, [])
    assert watchdog.stalled_signal() is None

    clock.now += 70.0  # past 3 check intervals (15 s) and the 60 s stall timeout
    assert watchdog.stalled_signal() is None


def test_a_check_under_three_intervals_late_still_judges_the_counter() -> None:
    counters = {"loop": 0}
    clock = _Clock()
    watchdog = _watchdog(counters, clock, [])
    for _ in range(12):  # t=0..55: still, but under the 60 s timeout
        assert watchdog.stalled_signal() is None
        clock.now += 5.0
    clock.now += 9.0  # this check is 14 s after the last: late, not a pause

    assert watchdog.stalled_signal() == "loop"


def test_watchdog_thread_ends_the_process_when_a_counter_stalls() -> None:
    exited = threading.Event()
    reasons: list[str] = []

    def _exit(reason: str) -> None:
        reasons.append(reason)
        exited.set()

    watchdog = LivenessWatchdog(
        signals={"the event loop": lambda: 7},
        exit_process=_exit,
        stall_timeout_s=0.05,
        check_interval_s=0.01,
    )
    watchdog.start()
    try:
        assert exited.wait(timeout=10.0)
    finally:
        watchdog.stop()

    assert reasons == ["Liveness watchdog: the event loop made no progress for 0 s"]


def test_stopped_watchdog_no_longer_judges() -> None:
    reasons: list[str] = []
    watchdog = LivenessWatchdog(
        signals={"the event loop": lambda: 7},
        exit_process=reasons.append,
        stall_timeout_s=0.2,
        check_interval_s=0.01,
    )
    watchdog.start()
    watchdog.stop()

    assert reasons == []
    assert all(thread.name != "liveness-watchdog" for thread in threading.enumerate())


@pytest.mark.asyncio
async def test_heartbeat_advances_while_the_loop_turns() -> None:
    heartbeat = LoopHeartbeat()
    task = asyncio.create_task(heartbeat.run())
    await asyncio.sleep(0)
    first = heartbeat.count
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert first == 1
