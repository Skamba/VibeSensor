from __future__ import annotations

import tempfile
import time
from pathlib import Path

import pytest
from _update_manager_test_helpers import (
    FakeRunner,
    OfflineReleaseFetcher,
    cancel_task,
    patch_validation_environment,
)

from vibesensor.common.exceptions import ConfigurationError
from vibesensor.updates.manager import UpdateManager
from vibesensor.updates.models import UpdatePhase, UpdateState
from vibesensor.updates.runtime import build_update_manager
from vibesensor.updates.status.payload_codec import UpdateStateStore


class TestUpdateManager:
    def make_manager(self, *, runner: FakeRunner | None = None) -> tuple[UpdateManager, FakeRunner]:
        active_runner = runner or FakeRunner()
        manager = build_update_manager(
            runner=active_runner,
            repo_path="/tmp/fakerepo",
            state_store=UpdateStateStore(Path(tempfile.mkdtemp()) / "update_status.json"),
            server_release_fetcher=OfflineReleaseFetcher(),
        )
        return manager, active_runner

    def test_initial_status_is_idle(self) -> None:
        manager, _ = self.make_manager()
        assert manager.status.state == UpdateState.idle
        assert manager.status.phase == UpdatePhase.idle

    def test_start_rejects_an_invalid_request_before_starting_a_job(self) -> None:
        manager, _ = self.make_manager()
        with pytest.raises(ConfigurationError, match="SSID"):
            manager.start("", "pw")
        assert manager.job_task is None
        assert manager.status.state == UpdateState.idle

    def test_cancel_returns_false_when_idle(self) -> None:
        manager, _ = self.make_manager()
        assert manager.cancel() is False

    @pytest.mark.asyncio
    async def test_start_sets_ssid_and_timestamps(self) -> None:
        runner = FakeRunner()
        runner.set_response("python3 -c pass", 0)
        manager, _ = self.make_manager(runner=runner)

        before = time.time()
        with patch_validation_environment():
            manager.start("MyWifi", "pw")
            after = time.time()

            assert manager.status.ssid == "MyWifi"
            assert before <= manager.status.started_at <= after
            await cancel_task(manager)
