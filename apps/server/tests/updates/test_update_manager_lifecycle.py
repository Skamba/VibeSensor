"""How a supervised update job ends: what the manager persists for each way out."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from vibesensor.common.exceptions import UpdateCleanupError, UpdateError
from vibesensor.updates.manager import UpdateManager
from vibesensor.updates.models import (
    UpdateJobStatus,
    UpdateRequest,
    UpdateState,
    UpdateTerminalState,
)
from vibesensor.updates.status.payload_codec import UpdateStateStore
from vibesensor.updates.status.tracker import UpdateStatusTracker

_REQUEST = UpdateRequest("TestNet", "pass123")


class _Job:
    """An update job that raises *error*, or runs until it is cancelled."""

    def __init__(
        self, *, error: Exception | None = None, cleanup_error: Exception | None = None
    ) -> None:
        self.started = asyncio.Event()
        self._error = error
        self._cleanup_error = cleanup_error

    async def run(self, *, request: UpdateRequest) -> None:
        assert request == _REQUEST
        self.started.set()
        if self._error is not None:
            raise self._error
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError as exc:
            if self._cleanup_error is not None:
                raise self._cleanup_error from exc
            raise


def _build_manager(
    tmp_path: Path, job: object, *, timeout_s: float = 10.0
) -> tuple[UpdateManager, UpdateStateStore]:
    state_store = UpdateStateStore(tmp_path / "update_status.json")
    manager = UpdateManager(
        status=UpdateStatusTracker(state_store=state_store),
        job=job,
        usb_status_service=MagicMock(),
        timeout_s=timeout_s,
    )
    return manager, state_store


def _persisted(state_store: UpdateStateStore) -> UpdateJobStatus:
    assert _REQUEST.password not in state_store.path.read_text(encoding="utf-8")
    status = state_store.load()
    assert status is not None
    return status


def test_cancel_returns_false_when_idle(tmp_path: Path) -> None:
    manager, _store = _build_manager(tmp_path, SimpleNamespace(run=AsyncMock()))

    assert manager.status == UpdateJobStatus()
    assert manager.cancel() is False


@pytest.mark.asyncio
async def test_a_second_update_is_refused_while_one_runs(tmp_path: Path) -> None:
    job = _Job()
    manager, state_store = _build_manager(tmp_path, job)
    manager.start(_REQUEST)
    await job.started.wait()

    running = _persisted(state_store)
    assert running.state == UpdateState.running
    assert running.ssid == "TestNet"
    assert running.started_at is not None
    with pytest.raises(UpdateError, match="already in progress"):
        manager.start(_REQUEST)

    manager.cancel()
    await asyncio.wait({manager.job_task})


@pytest.mark.parametrize(
    ("ending", "job_errors", "raised", "terminal_state", "issues"),
    [
        pytest.param(
            "by itself",
            {"error": UpdateError("transport failed", phase="downloading")},
            None,
            UpdateTerminalState.workflow_failed,
            [("downloading", "transport failed")],
            id="update-error",
        ),
        pytest.param(
            "by itself",
            {"error": UpdateCleanupError("hotspot is gone", phase="cleanup")},
            UpdateCleanupError,
            UpdateTerminalState.cleanup_failed,
            [("cleanup", "hotspot is gone")],
            id="cleanup-error",
        ),
        pytest.param(
            "timeout",
            {},
            None,
            UpdateTerminalState.timeout,
            [("timeout", "Update timed out after 0.01s")],
            id="timeout",
        ),
        pytest.param(
            "timeout",
            {"cleanup_error": UpdateCleanupError("hotspot is gone")},
            None,
            UpdateTerminalState.timeout_cleanup_failed,
            [("timeout", "Update timed out after 0.01s"), ("cleanup", "hotspot is gone")],
            id="timeout-then-cleanup-error",
        ),
        pytest.param(
            "cancel",
            {},
            asyncio.CancelledError,
            UpdateTerminalState.cancelled_cleanly,
            [("cancelled", "Update was cancelled")],
            id="cancel",
        ),
        pytest.param(
            "cancel",
            {"cleanup_error": UpdateCleanupError("hotspot is gone")},
            asyncio.CancelledError,
            UpdateTerminalState.cancelled_cleanup_failed,
            [("cancelled", "Update was cancelled"), ("cleanup", "hotspot is gone")],
            id="cancel-then-cleanup-error",
        ),
    ],
)
@pytest.mark.asyncio
async def test_a_failed_update_persists_why_it_ended(
    tmp_path: Path,
    ending: str,
    job_errors: dict[str, Exception],
    raised: type[BaseException] | None,
    terminal_state: UpdateTerminalState,
    issues: list[tuple[str, str]],
) -> None:
    job = _Job(**job_errors)
    manager, state_store = _build_manager(
        tmp_path, job, timeout_s=0.01 if ending == "timeout" else 10.0
    )
    manager.start(_REQUEST)
    await job.started.wait()
    if ending == "cancel":
        assert manager.cancel() is True
    task = manager.job_task
    assert task is not None
    (outcome,) = await asyncio.gather(task, return_exceptions=True)

    assert (None if outcome is None else type(outcome)) is raised
    status = _persisted(state_store)
    assert status.state == UpdateState.failed
    assert status.terminal_state == terminal_state
    assert status.finished_at is not None
    assert [(issue.phase, issue.message) for issue in status.issues] == issues
