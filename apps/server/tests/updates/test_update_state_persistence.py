"""Tests for update state persistence and interrupted-job recovery."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest
from _update_manager_test_helpers import OfflineReleaseFetcher, patch_validation_environment

from vibesensor.updates.manager import UpdateManager
from vibesensor.updates.models import (
    UpdateIssue,
    UpdateJobStatus,
    UpdatePhase,
    UpdateRequest,
    UpdateRuntimeDetails,
    UpdateState,
    UpdateTransport,
)
from vibesensor.updates.runner import CommandRunner
from vibesensor.updates.runtime import build_update_manager
from vibesensor.updates.status.payload_codec import (
    UpdateStateStore,
)
from vibesensor.updates.status.tracker import (
    UpdatePhaseTransitionError,
    UpdateStatusTracker,
)

# ---------------------------------------------------------------------------
# Fake runner (minimal; only records calls)
# ---------------------------------------------------------------------------


class FakeRunner(CommandRunner):
    """Test double that returns rc=0 for everything."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict]] = []
        self.responses: list[tuple[str, tuple[int, str, str]]] = []
        self.default_response: tuple[int, str, str] = (0, "", "")

    def set_response(self, match_substr: str, rc: int, stdout: str = "", stderr: str = "") -> None:
        self.responses.append((match_substr, (rc, stdout, stderr)))

    async def run(
        self,
        args: list[str],
        *,
        timeout: float = 30,
        env: dict[str, str] | None = None,
        privileged: bool = False,
    ) -> tuple[int, str, str]:
        self.calls.append((list(args), {"timeout": timeout, "env": env, "privileged": privileged}))
        joined = " ".join(args)
        for match_substr, response in self.responses:
            if match_substr in joined:
                return response
        return self.default_response


# ---------------------------------------------------------------------------
# Shared helpers / fixtures
# ---------------------------------------------------------------------------


def _running_status(
    phase: UpdatePhase,
    *,
    finished_at: float | None = None,
    ssid: str = "",
    log_tail: list[str] | None = None,
) -> UpdateJobStatus:
    return UpdateJobStatus(
        state=UpdateState.running,
        phase=phase,
        started_at=time.time() - 60,
        finished_at=finished_at,
        ssid=ssid,
        log_tail=[] if log_tail is None else log_tail,
    )


@pytest.fixture
def update_env(
    tmp_path: Path,
) -> tuple[Path, UpdateStateStore, FakeRunner, Callable[..., UpdateManager]]:
    """Provide ``(state_path, store, runner, make_mgr)`` for update-state tests.

    ``make_mgr(**overrides)`` creates an ``UpdateManager`` wired to *store* and
    *runner* (both reused across calls within the same test).
    """
    state_path = tmp_path / "state.json"
    store = UpdateStateStore(path=state_path)
    runner = FakeRunner()

    def _make_mgr(**kw: object) -> UpdateManager:
        return build_update_manager(
            runner=kw.pop("runner", runner),
            repo_path=kw.pop("repo_path", str(tmp_path / "repo")),
            state_store=kw.pop("state_store", store),
            server_release_fetcher=OfflineReleaseFetcher(),
        )

    return state_path, store, runner, _make_mgr


# ---------------------------------------------------------------------------
# UpdateStateStore: save / load / corruption
# ---------------------------------------------------------------------------


class TestUpdateStateStore:
    def test_save_and_load(self, tmp_path: Path) -> None:
        path = tmp_path / "state.json"
        store = UpdateStateStore(path=path)

        status = UpdateJobStatus(
            state=UpdateState.running,
            phase=UpdatePhase.downloading,
            transport=UpdateTransport.wifi,
            started_at=1700000000.0,
            ssid="TestWifi",
            issues=[UpdateIssue(phase="validating", message="ok")],
            log_tail=["log entry 1"],
        )
        store.save(status)
        assert path.is_file()

        loaded = store.load()
        assert loaded is not None
        assert loaded.state == UpdateState.running
        assert loaded.phase == UpdatePhase.downloading
        assert loaded.transport == UpdateTransport.wifi
        assert loaded.ssid == "TestWifi"
        assert loaded.phase_started_at is None
        assert len(loaded.issues) == 1
        assert loaded.issues[0].message == "ok"
        assert loaded.log_tail == ["log entry 1"]

    @pytest.mark.parametrize(
        "file_content",
        [
            pytest.param(None, id="missing_file"),
            pytest.param("{this is not valid json}", id="corrupted_json"),
            pytest.param("", id="empty_file"),
            pytest.param('{"state": "bogus", "phase": "idle"}', id="unsupported_enum"),
            pytest.param('{"started_at": "10.5", "log_tail": ["ok", 7]}', id="legacy_shape"),
        ],
    )
    def test_load_returns_none_for_bad_input(
        self,
        tmp_path: Path,
        file_content: str | None,
    ) -> None:
        path = tmp_path / "state.json"
        if file_content is not None:
            path.write_text(file_content, encoding="utf-8")
        store = UpdateStateStore(path=path)
        assert store.load() is None

    def test_save_creates_parent_dirs(self, tmp_path: Path) -> None:
        path = tmp_path / "a" / "b" / "state.json"
        store = UpdateStateStore(path=path)
        store.save(UpdateJobStatus())
        assert path.is_file()

    def test_atomic_write_leaves_no_temp_files(self, tmp_path: Path) -> None:
        path = tmp_path / "state.json"
        store = UpdateStateStore(path=path)
        store.save(UpdateJobStatus())
        # Only the final file should exist (no .tmp leftovers)
        assert list(tmp_path.iterdir()) == [path]


# ---------------------------------------------------------------------------
# Startup recovery for interrupted jobs
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestStartupRecovery:
    async def test_interrupted_running_job_becomes_failed(self, update_env) -> None:
        """A persisted running job (no finished_at) is marked failed on startup."""
        state_path, store, _, make_mgr = update_env

        store.save(
            _running_status(
                UpdatePhase.installing,
                ssid="CrashNet",
                log_tail=["some log"],
            ),
        )
        mgr = make_mgr()

        assert mgr.status.state == UpdateState.running
        await mgr.startup_recover()

        assert mgr.status.state == UpdateState.failed
        assert mgr.status.finished_at is not None
        assert [(i.phase, i.message) for i in mgr.status.issues][0] == (
            "startup",
            "Update interrupted by server restart",
        )

        reloaded = store.load()
        assert reloaded is not None
        assert reloaded.state == UpdateState.failed
        assert reloaded.finished_at is not None

    async def test_idle_status_no_recovery_needed(self, update_env) -> None:
        """An idle persisted status should not trigger recovery."""
        _, store, _, make_mgr = update_env
        store.save(UpdateJobStatus())
        mgr = make_mgr()

        await mgr.startup_recover()
        assert mgr.status.state == UpdateState.idle
        assert mgr.status.finished_at is None

    async def test_finished_running_job_no_recovery(self, update_env) -> None:
        """A running job WITH finished_at set does not trigger recovery."""
        _, store, _, make_mgr = update_env
        store.save(
            _running_status(
                UpdatePhase.done,
                finished_at=time.time() - 30,
            ),
        )
        mgr = make_mgr()

        await mgr.startup_recover()
        issue_messages = [i.message for i in mgr.status.issues]
        assert not any("interrupted" in m.lower() for m in issue_messages)

    async def test_recovery_attempts_network_cleanup(self, update_env) -> None:
        """Startup recovery attempts to clean up uplink and restore hotspot."""
        _, store, runner, make_mgr = update_env
        store.save(_running_status(UpdatePhase.connecting_wifi))
        mgr = make_mgr()

        await mgr.startup_recover()

        all_args = [" ".join(c[0]) for c in runner.calls]
        assert any("connection down" in a for a in all_args)
        assert any("connection delete" in a for a in all_args)
        assert any("connection up" in a for a in all_args)

    async def test_recovery_handles_nmcli_failure_gracefully(self, update_env) -> None:
        """If nmcli fails during recovery, it adds issues but doesn't crash."""
        _, store, runner, make_mgr = update_env
        store.save(_running_status(UpdatePhase.downloading))
        runner.default_response = (1, "", "nmcli not found")

        with (
            patch("vibesensor.updates.wifi.wifi_config.HOTSPOT_RESTORE_RETRIES", 1),
            patch("vibesensor.updates.wifi.wifi_config.HOTSPOT_RESTORE_DELAY_S", 0),
        ):
            mgr = make_mgr()
            await mgr.startup_recover()

        assert mgr.status.state == UpdateState.failed
        assert mgr.status.finished_at is not None
        assert [(i.phase, i.message) for i in mgr.status.issues] == [
            ("startup", "Update interrupted by server restart"),
            ("restoring_hotspot", "Failed to restore hotspot after retries"),
            ("cleanup", "Failed to restore hotspot after interrupted update"),
        ]


# ---------------------------------------------------------------------------
# Persistence during update lifecycle
# ---------------------------------------------------------------------------


class TestPersistenceDuringLifecycle:
    def test_phase_transition_updates_phase_started_and_updated_at(self, tmp_path: Path) -> None:
        state_path = tmp_path / "state.json"
        store = UpdateStateStore(path=state_path)
        tracker = UpdateStatusTracker(state_store=store)

        tracker.start_job(
            UpdateRequest(
                transport=UpdateTransport.wifi,
                ssid="TestNet",
                password="",
            )
        )
        tracker.transition(UpdatePhase.stopping_hotspot)
        tracker.transition(UpdatePhase.connecting_wifi)
        tracker.transition(UpdatePhase.checking)
        started_phase_at = tracker.status.phase_started_at
        started_updated_at = tracker.status.updated_at
        assert started_phase_at is not None
        assert started_updated_at is not None

        time.sleep(0.01)
        tracker.transition(UpdatePhase.downloading)

        assert tracker.status.phase == UpdatePhase.downloading
        assert tracker.status.phase_started_at is not None
        assert tracker.status.updated_at is not None
        assert tracker.status.phase_started_at > started_phase_at
        assert tracker.status.updated_at >= tracker.status.phase_started_at

    def test_success_is_persisted_even_without_a_message(self, tmp_path: Path) -> None:
        store = UpdateStateStore(path=tmp_path / "state.json")
        tracker = UpdateStatusTracker(state_store=store)
        tracker.start_job(
            UpdateRequest(transport=UpdateTransport.wifi, ssid="TestNet", password="")
        )
        for phase in (
            UpdatePhase.stopping_hotspot,
            UpdatePhase.connecting_wifi,
            UpdatePhase.checking,
        ):
            tracker.transition(phase)

        tracker.mark_success()

        persisted = UpdateStateStore(path=tmp_path / "state.json").load()
        assert persisted is not None
        assert persisted.state == UpdateState.success
        assert persisted.phase == UpdatePhase.done

    @pytest.mark.parametrize("ending", ["cleanup", "interrupted"])
    def test_an_update_ending_after_the_clock_stepped_back_is_still_reported(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str
    ) -> None:
        """The Pi has no RTC: joining Wi-Fi lets NTP step a clock set from the
        browser back. The finished update must still load after the restart."""
        clock = [2_000_000_000.0]
        monkeypatch.setattr("vibesensor.updates.status.tracker.time.time", lambda: clock[0])
        tracker = UpdateStatusTracker(state_store=UpdateStateStore(tmp_path / "state.json"))
        tracker.start_job(
            UpdateRequest(transport=UpdateTransport.wifi, ssid="TestNet", password="")
        )
        clock[0] -= 3600.0

        if ending == "cleanup":
            message = "Download failed"
            tracker.add_issue("downloading", message, "")
            tracker.finish_cleanup()
        else:
            message = "Update interrupted by restart"
            tracker.mark_interrupted(message)

        persisted = UpdateStateStore(tmp_path / "state.json").load()
        assert persisted is not None
        assert persisted.state == UpdateState.failed
        assert persisted.issues[-1].message == message
        assert persisted.started_at is not None and persisted.finished_at is not None
        assert persisted.finished_at >= persisted.started_at

    def test_invalid_phase_transition_raises(self, tmp_path: Path) -> None:
        tracker = UpdateStatusTracker(
            state_store=UpdateStateStore(tmp_path / "state.json"),
        )

        tracker.start_job(
            UpdateRequest(
                transport=UpdateTransport.wifi,
                ssid="TestNet",
                password="",
            )
        )

        with pytest.raises(
            UpdatePhaseTransitionError,
            match="Invalid update phase transition: validating -> downloading",
        ):
            tracker.transition(UpdatePhase.downloading)

    def test_tracker_updates_in_memory_and_persists_on_flush(
        self,
        tmp_path: Path,
    ) -> None:
        state_path = tmp_path / "state.json"
        store = UpdateStateStore(path=state_path)
        tracker = UpdateStatusTracker(state_store=store)

        tracker.start_job(
            UpdateRequest(
                transport=UpdateTransport.wifi,
                ssid="TestNet",
                password="",
            )
        )
        tracker.set_runtime(UpdateRuntimeDetails(version="1.2.3"))
        tracker.log("runtime collected")
        tracker.extend_issues(
            [
                UpdateIssue(
                    phase="diagnostics",
                    message="Wi-Fi warning",
                    detail="dns probe failed once",
                ),
            ],
        )

        # In-memory state is always up-to-date
        assert tracker.status.runtime == UpdateRuntimeDetails(version="1.2.3")
        assert tracker.status.log_tail[-1] == "runtime collected"
        assert tracker.status.issues[-1].message == "Wi-Fi warning"

        # Disk state is only updated after explicit persist
        tracker.persist()
        loaded = store.load()
        assert loaded is not None
        assert loaded.runtime == UpdateRuntimeDetails(version="1.2.3")
        assert loaded.updated_at is not None
        assert loaded.log_tail[-1] == "runtime collected"
        assert loaded.issues[-1].message == "Wi-Fi warning"

    @pytest.mark.asyncio
    async def test_state_persisted_on_start(self, update_env) -> None:
        """Calling start() persists the initial running status."""
        _, store, runner, make_mgr = update_env
        runner.set_response("python3 -c pass", 0)
        runner.set_response("nmcli", 1, "", "not available")
        mgr = make_mgr()

        with patch_validation_environment():
            mgr.start("TestNet", "")
            loaded = store.load()
            assert loaded is not None
            assert loaded.state == UpdateState.running
            task = mgr.job_task
            if task is not None:
                mgr.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    @pytest.mark.asyncio
    async def test_state_persisted_after_job_ends(self, update_env) -> None:
        """After the update job finishes, the final state is persisted."""
        _, store, runner, make_mgr = update_env
        runner.set_response("python3 -c pass", 1, "", "no privileged helper")
        mgr = make_mgr()

        with (
            patch_validation_environment(),
            patch(
                "vibesensor.updates.job.UpdateJob._find_latest_release",
                side_effect=AssertionError("release resolution should not run without privileges"),
            ),
        ):
            mgr.start("TestNet", "")
            task = mgr.job_task
            assert task is not None
            await asyncio.wait_for(task, timeout=10)

        loaded = store.load()
        assert loaded is not None
        assert loaded.state == UpdateState.failed
        assert loaded.finished_at is not None

    @pytest.mark.asyncio
    async def test_manager_loads_persisted_state_on_init(self, update_env) -> None:
        """A new UpdateManager instance loads previously persisted state."""
        _, store, _, make_mgr = update_env

        store.save(
            UpdateJobStatus(
                state=UpdateState.success,
                phase=UpdatePhase.done,
                started_at=1700000000.0,
                finished_at=1700000120.0,
                last_success_at=1700000120.0,
                ssid="DoneNet",
                exit_code=0,
            ),
        )
        mgr = make_mgr()

        assert mgr.status.state == UpdateState.success
        assert mgr.status.phase == UpdatePhase.done
        assert mgr.status.ssid == "DoneNet"
        assert mgr.status.exit_code == 0
