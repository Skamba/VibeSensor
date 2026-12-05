"""Background-task ownership for the runtime lifecycle.

Two cooperating pieces with different jobs:

- ``BackgroundTaskCoordinator`` owns the lifecycle-scoped AnyIO task group:
  it spawns named tasks, tracks which are alive, and cancels them on shutdown.
- ``TaskSupervisor`` wraps one task body with restart/backoff policy, records
  failures in ``RuntimeHealthState``, and ends the process when a critical
  task cannot be kept running.

``LifecycleManager`` starts each supervised service as
``coordinator.start(lambda: supervisor.run(factory, name=...), name=...)``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager

import anyio
from anyio.abc import TaskGroup

from vibesensor.app.process_exit import ExitProcess
from vibesensor.common.failure_utils import bounded_failure_message
from vibesensor.health.state import RuntimeHealthState

__all__ = [
    "BackgroundTaskCoordinator",
    "TaskSupervisor",
    "task_failure_message",
]

TaskFactory = Callable[[], Awaitable[object]]

_TASK_RESTART_MAX_ATTEMPTS = 3
_TASK_RESTART_BASE_DELAY_S = 1.0
_TASK_RESTART_MAX_DELAY_S = 60.0
_TASK_RESTART_RESET_AFTER_S = 60.0
_TASK_RESTART_MAX_EXPONENT = 32
"""Doubling past this is far beyond any ``max_delay_s``; it keeps ``2**n`` a small float."""


def task_failure_message(exc: BaseException) -> str:
    """Normalize a task failure into a bounded health-state message."""

    return bounded_failure_message(exc, max_length=240)


class TaskSupervisor:
    """Keep managed services running: restart with backoff, then exit or keep retrying.

    A service that raises, or returns, is restarted after a delay that doubles
    from ``base_delay_s`` up to ``max_delay_s``; while it waits, its failure is
    listed in ``RuntimeHealthState.background_task_failures``. A service that
    ran for ``reset_after_s`` starts again from the first delay.

    After ``max_attempts`` restarts in a row a *critical* service ends the
    process (``exit_process``): the server cannot do its job without it, and a
    fresh process is the only repair left. Any other service keeps being
    restarted every ``max_delay_s``.
    """

    __slots__ = (
        "_base_delay_s",
        "_exit_process",
        "_health_state",
        "_logger",
        "_max_attempts",
        "_max_delay_s",
        "_monotonic",
        "_reset_after_s",
    )

    def __init__(
        self,
        *,
        health_state: RuntimeHealthState,
        logger: logging.Logger,
        exit_process: ExitProcess,
        max_attempts: int = _TASK_RESTART_MAX_ATTEMPTS,
        base_delay_s: float = _TASK_RESTART_BASE_DELAY_S,
        max_delay_s: float = _TASK_RESTART_MAX_DELAY_S,
        reset_after_s: float = _TASK_RESTART_RESET_AFTER_S,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._health_state = health_state
        self._logger = logger
        self._exit_process = exit_process
        self._max_attempts = max_attempts
        self._base_delay_s = base_delay_s
        self._max_delay_s = max_delay_s
        self._reset_after_s = reset_after_s
        self._monotonic = monotonic

    def _restart_delay_s(self, restart_count: int) -> float:
        # The exponent is capped, not the count (the log names the real restart):
        # a task failing for days would otherwise overflow a float at 2**1024.
        exponent = min(max(0, restart_count - 1), _TASK_RESTART_MAX_EXPONENT)
        return float(min(self._max_delay_s, self._base_delay_s * (2**exponent)))

    async def run(
        self,
        task_factory: TaskFactory,
        *,
        name: str,
        critical: bool = False,
    ) -> None:
        """Run a supervised task inline inside the owning task group."""

        cancelled_exc_class = anyio.get_cancelled_exc_class()
        restart_count = 0
        while True:
            started_at = self._monotonic()
            try:
                await task_factory()
            except cancelled_exc_class:
                raise
            except Exception as exc:
                failure: Exception = exc
            else:
                failure = RuntimeError(f"managed task {name} exited unexpectedly")
            if self._monotonic() - started_at >= self._reset_after_s:
                restart_count = 0
            message = task_failure_message(failure)
            self._health_state.record_task_failure(name, message)
            if critical and restart_count >= self._max_attempts:
                self._logger.error(
                    "Critical task %s failed again after %d restarts: %s",
                    name,
                    restart_count,
                    message,
                    exc_info=failure,
                )
                self._exit_process(f"Critical task {name} keeps failing")
                return
            restart_count += 1
            delay_s = self._restart_delay_s(restart_count)
            self._logger.error(
                "Managed task %s failed; restarting in %.1fs (restart %d): %s",
                name,
                delay_s,
                restart_count,
                message,
                exc_info=failure,
            )
            await anyio.sleep(delay_s)
            self._health_state.clear_task_failure(name)


class BackgroundTaskCoordinator:
    """Own the lifecycle-scoped AnyIO task group for background services.

    A task is tracked, and cancellable, from the moment ``start()`` returns.
    ``start_soon`` only schedules the task body, so its cancel scope is created
    and registered synchronously in ``start()``; a task cancelled before it first
    runs skips its body. Otherwise a ``cancel_all()``/``close()`` issued before
    the spawned task was scheduled would find nothing to cancel and ``close()``
    would wait forever on a body that started afterwards.
    """

    __slots__ = (
        "_all_done",
        "_cancelling",
        "_logger",
        "_task_group",
        "_task_group_cm",
        "_task_scopes",
    )

    def __init__(
        self,
        *,
        logger: logging.Logger,
    ) -> None:
        self._logger = logger
        self._all_done = anyio.Event()
        self._all_done.set()
        self._cancelling = False
        self._task_group: TaskGroup | None = None
        self._task_group_cm: AbstractAsyncContextManager[TaskGroup] | None = None
        self._task_scopes: dict[str, anyio.CancelScope] = {}

    @property
    def tasks(self) -> list[str]:
        return sorted(self._task_scopes)

    async def open(self) -> None:
        if self._task_group is not None:
            return
        self._cancelling = False
        self._task_group_cm = anyio.create_task_group()
        self._task_group = await self._task_group_cm.__aenter__()

    async def close(self) -> None:
        """Cancel every tracked task and wait for the task group to exit."""

        if self._task_group_cm is None:
            return
        self._cancel_tracked()
        await self._task_group_cm.__aexit__(None, None, None)
        self._task_group = None
        self._task_group_cm = None

    def _cancel_tracked(self) -> None:
        self._cancelling = True
        for cancel_scope in list(self._task_scopes.values()):
            cancel_scope.cancel()

    def _untrack(self, name: str, cancel_scope: anyio.CancelScope) -> None:
        if self._task_scopes.get(name) is cancel_scope:
            del self._task_scopes[name]
        if not self._task_scopes:
            self._all_done.set()

    async def _run_tracked(
        self,
        task_factory: TaskFactory,
        name: str,
        cancel_scope: anyio.CancelScope,
    ) -> None:
        cancelled_exc_class = anyio.get_cancelled_exc_class()
        try:
            if cancel_scope.cancel_called:
                return
            with cancel_scope:
                try:
                    await task_factory()
                except cancelled_exc_class:
                    return
        finally:
            self._untrack(name, cancel_scope)

    def start(
        self,
        task_factory: TaskFactory,
        *,
        name: str,
    ) -> None:
        if self._task_group is None:
            raise RuntimeError("BackgroundTaskCoordinator.start() called before open()")
        if name in self._task_scopes:
            raise RuntimeError(f"background task {name!r} is already running")
        cancel_scope = anyio.CancelScope()
        if self._cancelling:
            cancel_scope.cancel()
        if not self._task_scopes:
            self._all_done = anyio.Event()
        self._task_scopes[name] = cancel_scope
        self._task_group.start_soon(self._run_tracked, task_factory, name, cancel_scope, name=name)

    async def cancel_all(self, *, timeout_s: float) -> list[str]:
        if self._task_group is None:
            return []
        self._cancel_tracked()
        with anyio.move_on_after(timeout_s) as scope:
            await self._all_done.wait()
        lingering = self.tasks if scope.cancel_called else []
        if lingering:
            self._logger.warning(
                "%d background task(s) did not finish within the cancellation "
                "deadline and remain pending: %s",
                len(lingering),
                lingering,
            )
        return lingering
