"""Supervised restart/backoff and task-group tracking/cancellation for background tasks."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from unittest.mock import MagicMock, patch

import anyio
import pytest

from vibesensor.app.background_tasks import BackgroundTaskCoordinator, TaskSupervisor
from vibesensor.health.state import RuntimeHealthState


def _supervisor(
    health_state: RuntimeHealthState,
    exits: list[str],
    *,
    monotonic: Callable[[], float] = time.monotonic,
    **kwargs: float,
) -> TaskSupervisor:
    return TaskSupervisor(
        health_state=health_state,
        logger=logging.getLogger("vibesensor.app.lifecycle"),
        exit_process=exits.append,
        monotonic=monotonic,
        **kwargs,
    )


class _StopSupervisor(Exception):
    """Raised by a fake sleep to end a supervisor loop that would run forever."""


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [ValueError("boom"), KeyError("boom"), OSError("boom")])
async def test_supervisor_restarts_task_after_any_exception_and_clears_health(
    failure: Exception,
) -> None:
    """One odd datagram or one bad FFT input must not end a service for the drive."""
    health_state = RuntimeHealthState()
    exits: list[str] = []
    supervisor = _supervisor(health_state, exits, base_delay_s=0.0, max_delay_s=0.0)
    restart_started = asyncio.Event()
    call_count = 0

    async def task_factory() -> None:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise failure
        restart_started.set()
        await asyncio.Future()

    task = asyncio.create_task(supervisor.run(task_factory, name="udp-data-consumer"))
    try:
        await asyncio.wait_for(restart_started.wait(), timeout=1.0)
        assert call_count == 2
        assert health_state.background_task_failures == {}
        assert exits == []
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_supervisor_restarts_task_that_returns() -> None:
    health_state = RuntimeHealthState()
    exits: list[str] = []
    supervisor = _supervisor(health_state, exits)
    call_count = 0
    failures_during_backoff: list[dict[str, str]] = []

    async def _fake_sleep(delay: float) -> None:
        del delay
        failures_during_backoff.append(dict(health_state.background_task_failures))
        if call_count >= 2:
            raise _StopSupervisor

    async def task_factory() -> None:
        nonlocal call_count
        call_count += 1

    with (
        patch("vibesensor.app.background_tasks.anyio.sleep", side_effect=_fake_sleep),
        pytest.raises(_StopSupervisor),
    ):
        await supervisor.run(task_factory, name="metrics-log")

    assert call_count == 2
    assert failures_during_backoff[0] == {
        "metrics-log": "managed task metrics-log exited unexpectedly"
    }


@pytest.mark.asyncio
async def test_critical_task_exits_process_after_restart_budget() -> None:
    health_state = RuntimeHealthState()
    exits: list[str] = []
    supervisor = _supervisor(health_state, exits, max_attempts=2, base_delay_s=0.0)
    call_count = 0

    async def task_factory() -> None:
        nonlocal call_count
        call_count += 1
        raise ValueError("boom")

    await supervisor.run(task_factory, name="processing-loop", critical=True)

    assert call_count == 3  # the first run plus two restarts
    assert exits == ["Critical task processing-loop keeps failing"]
    assert health_state.background_task_failures["processing-loop"] == "boom"


@pytest.mark.asyncio
async def test_non_critical_task_keeps_restarting_at_capped_delay_without_exit() -> None:
    health_state = RuntimeHealthState()
    exits: list[str] = []
    supervisor = _supervisor(
        health_state,
        exits,
        max_attempts=2,
        base_delay_s=1.0,
        max_delay_s=4.0,
    )
    sleep_calls: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)
        if len(sleep_calls) >= 5:
            raise _StopSupervisor

    async def task_factory() -> None:
        raise RuntimeError("boom")

    with (
        patch("vibesensor.app.background_tasks.anyio.sleep", side_effect=_fake_sleep),
        pytest.raises(_StopSupervisor),
    ):
        await supervisor.run(task_factory, name="gps-speed")

    assert sleep_calls == [1.0, 2.0, 4.0, 4.0, 4.0]
    assert exits == []
    assert health_state.background_task_failures["gps-speed"] == "boom"


@pytest.mark.asyncio
async def test_a_task_failing_for_days_keeps_its_capped_delay_and_real_restart_count() -> None:
    # A non-critical task is restarted for as long as the server runs: after
    # about 1024 quick failures (17 h at the 60 s cap) 2**count overflowed a
    # float, the supervisor died and the task group cancelled every task.
    restarts = 1_100
    health_state = RuntimeHealthState()
    exits: list[str] = []
    logger = MagicMock(spec=logging.Logger)
    supervisor = TaskSupervisor(
        health_state=health_state,
        logger=logger,
        exit_process=exits.append,
        base_delay_s=1.0,
        max_delay_s=60.0,
    )
    sleep_calls: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)
        if len(sleep_calls) >= restarts:
            raise _StopSupervisor

    async def task_factory() -> None:
        raise RuntimeError("boom")

    with (
        patch("vibesensor.app.background_tasks.anyio.sleep", side_effect=_fake_sleep),
        pytest.raises(_StopSupervisor),
    ):
        await supervisor.run(task_factory, name="gps-speed")

    assert sleep_calls[:7] == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0]
    assert set(sleep_calls[6:]) == {60.0}
    # The log still names the real restart count, not a capped one.
    assert logger.error.call_args.args[3] == restarts
    assert exits == []


@pytest.mark.asyncio
async def test_critical_task_that_ran_long_enough_gets_a_fresh_restart_budget() -> None:
    health_state = RuntimeHealthState()
    exits: list[str] = []
    clock = iter([0.0, 100.0, 100.0, 200.0, 200.0, 201.0])
    supervisor = _supervisor(
        health_state,
        exits,
        monotonic=lambda: next(clock),
        max_attempts=1,
        base_delay_s=0.0,
        reset_after_s=60.0,
    )
    call_count = 0

    async def task_factory() -> None:
        nonlocal call_count
        call_count += 1
        raise ValueError("boom")

    await supervisor.run(task_factory, name="metrics-log", critical=True)

    # The second run's failure would use up the budget, had it not run for 100 s.
    assert call_count == 3
    assert exits == ["Critical task metrics-log keeps failing"]


@pytest.mark.asyncio
async def test_supervisor_does_not_treat_cancellation_as_failure() -> None:
    health_state = RuntimeHealthState()
    exits: list[str] = []
    supervisor = _supervisor(health_state, exits)

    task = asyncio.create_task(supervisor.run(asyncio.Event().wait, name="ws-broadcast"))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert health_state.background_task_failures == {}
    assert exits == []


@pytest.mark.asyncio
async def test_start_records_failure_via_task_supervisor() -> None:
    health_state = RuntimeHealthState()
    supervisor = _supervisor(health_state, [])
    coordinator = BackgroundTaskCoordinator(
        logger=logging.getLogger("vibesensor.app.lifecycle"),
    )
    await coordinator.open()

    async def _fail() -> None:
        raise RuntimeError("boom")

    coordinator.start(
        lambda: supervisor.run(_fail, name="update-startup-recover"),
        name="update-startup-recover",
    )

    for _ in range(10):
        if "update-startup-recover" in health_state.background_task_failures:
            break
        await asyncio.sleep(0)

    assert health_state.background_task_failures["update-startup-recover"] == "boom"
    assert coordinator.tasks == ["update-startup-recover"]  # waiting to restart
    await coordinator.cancel_all(timeout_s=1.0)
    await coordinator.close()


@pytest.mark.asyncio
async def test_cancel_all_reports_lingering_task_names_after_timeout(
    caplog: pytest.LogCaptureFixture,
) -> None:
    coordinator = BackgroundTaskCoordinator(
        logger=logging.getLogger("vibesensor.app.lifecycle"),
    )
    await coordinator.open()
    release = anyio.Event()

    async def _shielded_linger() -> None:
        cancelled_exc_class = anyio.get_cancelled_exc_class()
        try:
            await anyio.sleep_forever()
        except cancelled_exc_class:
            with anyio.CancelScope(shield=True):
                await release.wait()

    coordinator.start(_shielded_linger, name="stubborn-background")
    await asyncio.sleep(0)

    with caplog.at_level(logging.WARNING):
        lingering = await coordinator.cancel_all(timeout_s=0.01)

    assert lingering == ["stubborn-background"]
    assert coordinator.tasks == ["stubborn-background"]
    assert "stubborn-background" in caplog.text
    assert "remain pending" in caplog.text

    release.set()
    await coordinator.close()
    assert coordinator.tasks == []


@pytest.mark.asyncio
async def test_close_clears_finished_tasks() -> None:
    coordinator = BackgroundTaskCoordinator(
        logger=logging.getLogger("vibesensor.app.lifecycle"),
    )
    await coordinator.open()
    finished = anyio.Event()

    async def _done() -> None:
        finished.set()

    coordinator.start(_done, name="completed-background")
    await finished.wait()
    await asyncio.sleep(0)

    assert coordinator.tasks == []
    await coordinator.cancel_all(timeout_s=1.0)
    await coordinator.close()


# Upper bound for the immediate-stop regression tests: generous for a loaded CI
# host, but the pre-fix behaviour was an unbounded hang inside close().
_IMMEDIATE_STOP_DEADLINE_S = 5.0


@pytest.mark.asyncio
async def test_cancel_all_then_close_immediately_after_start_does_not_hang() -> None:
    coordinator = BackgroundTaskCoordinator(
        logger=logging.getLogger("vibesensor.app.lifecycle"),
    )
    await coordinator.open()
    body_entered = False

    async def _park_forever() -> None:
        nonlocal body_entered
        body_entered = True
        await anyio.sleep_forever()

    # No checkpoint between start() and cancel_all(): the spawned task has not run yet.
    coordinator.start(_park_forever, name="not-yet-running")
    assert coordinator.tasks == ["not-yet-running"]

    async with asyncio.timeout(_IMMEDIATE_STOP_DEADLINE_S):
        lingering = await coordinator.cancel_all(timeout_s=1.0)
        await coordinator.close()

    assert lingering == []
    assert coordinator.tasks == []
    assert body_entered is False


@pytest.mark.asyncio
async def test_close_immediately_after_start_does_not_hang() -> None:
    coordinator = BackgroundTaskCoordinator(
        logger=logging.getLogger("vibesensor.app.lifecycle"),
    )
    await coordinator.open()
    coordinator.start(anyio.sleep_forever, name="not-yet-running")

    async with asyncio.timeout(_IMMEDIATE_STOP_DEADLINE_S):
        await coordinator.close()

    assert coordinator.tasks == []


@pytest.mark.asyncio
async def test_start_after_cancel_all_is_cancelled_before_running() -> None:
    coordinator = BackgroundTaskCoordinator(
        logger=logging.getLogger("vibesensor.app.lifecycle"),
    )
    await coordinator.open()
    assert await coordinator.cancel_all(timeout_s=1.0) == []
    body_entered = False

    async def _park_forever() -> None:
        nonlocal body_entered
        body_entered = True
        await anyio.sleep_forever()

    coordinator.start(_park_forever, name="late-start")
    # Let the task group run it: it must end without entering the body, before
    # close() would cancel it anyway.
    for _ in range(5):
        await anyio.sleep(0)
    assert body_entered is False
    assert coordinator.tasks == []

    async with asyncio.timeout(_IMMEDIATE_STOP_DEADLINE_S):
        await coordinator.close()

    assert body_entered is False


@pytest.mark.asyncio
async def test_supervised_task_stopped_before_running_records_no_failure() -> None:
    health_state = RuntimeHealthState()
    supervisor = _supervisor(health_state, [])
    coordinator = BackgroundTaskCoordinator(
        logger=logging.getLogger("vibesensor.app.lifecycle"),
    )
    await coordinator.open()
    factory_calls = 0

    async def _park_forever() -> None:
        nonlocal factory_calls
        factory_calls += 1
        await anyio.sleep_forever()

    coordinator.start(
        lambda: supervisor.run(_park_forever, name="processing-loop"),
        name="processing-loop",
    )

    async with asyncio.timeout(_IMMEDIATE_STOP_DEADLINE_S):
        assert await coordinator.cancel_all(timeout_s=1.0) == []
        await coordinator.close()

    assert factory_calls == 0
    assert health_state.background_task_failures == {}
