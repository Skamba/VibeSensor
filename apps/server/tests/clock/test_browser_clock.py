"""Stepping an unsynchronised system clock to the browser's clock."""

from __future__ import annotations

import ctypes
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_support.history_db_lifecycle import create_corrupted_history_db

from vibesensor.clock import browser_clock
from vibesensor.clock.browser_clock import (
    CLOCK_STEP_THRESHOLD_S,
    BrowserClockCorrector,
    ClockAction,
    kernel_clock_synchronized,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from vibesensor.settings.ui_preferences import UiPreferencesService

_SERVER_NOW_S = 1_700_000_000.0
_HOUR_AHEAD_MS = int((_SERVER_NOW_S + 3600.0) * 1000)


class _Clock:
    def __init__(
        self,
        *,
        synchronized: bool | None = False,
        recording: bool = False,
        error: OSError | None = None,
    ) -> None:
        self.synchronized = synchronized
        self.recording = recording
        self.error = error
        self.steps: list[float] = []

    def step(self, epoch_s: float) -> None:
        if self.error is not None:
            raise self.error
        self.steps.append(epoch_s)

    def corrector(
        self,
        *,
        state_path: Path | None = None,
        boot_id: str = "boot-a",
        after_report: Callable[[], list[str]] = list,
    ) -> BrowserClockCorrector:
        return BrowserClockCorrector(
            recording=lambda: self.recording,
            state_path=state_path,
            after_report=after_report,
            synchronized=lambda: self.synchronized,
            step=self.step,
            now=lambda: _SERVER_NOW_S,
            boot_id=lambda: boot_id,
        )


def test_unsynchronised_clock_is_stepped_once_to_the_browser_clock(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = _Clock()
    corrector = clock.corrector()

    with caplog.at_level(logging.WARNING, logger="vibesensor.clock.browser_clock"):
        first = corrector.report(_HOUR_AHEAD_MS)
    second = corrector.report(_HOUR_AHEAD_MS)

    assert (first.action, first.offset_s) == (ClockAction.STEPPED, 3600.0)
    assert clock.steps == [_SERVER_NOW_S + 3600.0]
    assert "Stepped the unsynchronised system clock by +3600.0 s" in caplog.text
    # Once per boot: a later report never steps again.
    assert second.action is ClockAction.ALREADY_STEPPED
    assert len(clock.steps) == 1


@pytest.mark.parametrize(
    ("clock", "browser_ms", "action"),
    [
        (_Clock(), int((_SERVER_NOW_S - CLOCK_STEP_THRESHOLD_S) * 1000), "within_threshold"),
        (_Clock(synchronized=True), _HOUR_AHEAD_MS, "ntp_synchronized"),
        (_Clock(synchronized=None), _HOUR_AHEAD_MS, "sync_state_unknown"),
        (_Clock(recording=True), _HOUR_AHEAD_MS, "recording"),
    ],
    ids=["small-offset", "ntp-synced", "sync-unknown", "recording"],
)
def test_clock_is_left_alone_unless_unsynchronised_idle_and_far_off(
    clock: _Clock, browser_ms: int, action: str
) -> None:
    result = clock.corrector().report(browser_ms)

    assert result.action == action
    assert clock.steps == []


def test_recording_only_defers_the_step() -> None:
    clock = _Clock(recording=True)
    corrector = clock.corrector()

    assert corrector.report(_HOUR_AHEAD_MS).action is ClockAction.RECORDING
    clock.recording = False
    assert corrector.report(_HOUR_AHEAD_MS).action is ClockAction.STEPPED


@pytest.mark.parametrize(
    ("error", "logged"),
    [
        (PermissionError(1, "Operation not permitted"), "no CAP_SYS_TIME"),
        (OSError(22, "Invalid argument"), "Could not set the system clock"),
    ],
    ids=["no-cap-sys-time", "other-os-error"],
)
def test_a_failed_step_is_logged_once_and_not_retried(
    caplog: pytest.LogCaptureFixture, error: OSError, logged: str
) -> None:
    clock = _Clock(error=error)
    corrector = clock.corrector()

    with caplog.at_level(logging.INFO, logger="vibesensor.clock.browser_clock"):
        results = [corrector.report(_HOUR_AHEAD_MS).action for _ in range(3)]

    assert results == [ClockAction.NOT_PERMITTED] * 3
    assert caplog.text.count(logged) == 1


_WITHIN_MS = int(_SERVER_NOW_S * 1000)


@pytest.mark.parametrize(
    ("clock", "reports_ms", "trusted"),
    [
        (_Clock(synchronized=True), [], True),
        (_Clock(), [], False),
        (_Clock(), [_WITHIN_MS], True),
        (_Clock(), [_HOUR_AHEAD_MS], True),
        (_Clock(), [_HOUR_AHEAD_MS, _HOUR_AHEAD_MS], True),
        (_Clock(recording=True), [_HOUR_AHEAD_MS], False),
        (_Clock(error=PermissionError(1, "Operation not permitted")), [_HOUR_AHEAD_MS], False),
        (_Clock(synchronized=None), [], True),
        (_Clock(synchronized=None), [_HOUR_AHEAD_MS], False),
    ],
    ids=[
        "ntp-synced",
        "unsynced-no-browser-yet",
        "browser-agrees",
        "stepped",
        "stepped-then-a-far-off-browser",
        "far-off-while-recording",
        "far-off-not-permitted",
        "sync-unknown-no-browser",
        "sync-unknown-far-off",
    ],
)
def test_clock_is_trusted_once_ntp_or_a_browser_vouches_for_it(
    clock: _Clock, reports_ms: list[int], trusted: bool
) -> None:
    corrector = clock.corrector()
    for report_ms in reports_ms:
        corrector.report(report_ms)

    assert corrector.clock_trusted() is trusted


def test_a_service_restart_keeps_this_boots_verdict_and_a_reboot_drops_it(
    tmp_path: Path,
) -> None:
    """Stepping leaves the kernel clock unsynchronised, so the verdict must outlive the process."""
    state_path = tmp_path / "clock_state.json"
    clock = _Clock()
    assert clock.corrector(state_path=state_path).report(_HOUR_AHEAD_MS).action is (
        ClockAction.STEPPED
    )

    # An update restarts the service before any browser reconnects.
    restarted = clock.corrector(state_path=state_path)
    assert restarted.clock_trusted() is True
    # Still one step per boot: a browser with a wrong clock cannot step it again.
    assert restarted.report(_HOUR_AHEAD_MS).action is ClockAction.ALREADY_STEPPED
    assert clock.steps == [_SERVER_NOW_S + 3600.0]

    # A reboot loses the time again (no RTC): no verdict until a browser reports.
    rebooted = clock.corrector(state_path=state_path, boot_id="boot-b")
    assert rebooted.clock_trusted() is False
    assert rebooted.report(_HOUR_AHEAD_MS).action is ClockAction.STEPPED


def test_a_step_after_an_agreeing_report_is_saved_for_a_restart(tmp_path: Path) -> None:
    """The step is kept even when the trust verdict it leaves is the one already saved."""
    state_path = tmp_path / "clock_state.json"
    clock = _Clock()
    corrector = clock.corrector(state_path=state_path)
    # A browser close to the clock: trusted, nothing stepped.
    assert corrector.report(_WITHIN_MS).action is ClockAction.WITHIN_THRESHOLD
    # A second device far off steps the clock (still trusted).
    assert corrector.report(_HOUR_AHEAD_MS).action is ClockAction.STEPPED

    restarted = clock.corrector(state_path=state_path)

    # Still one step per boot after the restart.
    assert restarted.report(_HOUR_AHEAD_MS).action is ClockAction.ALREADY_STEPPED
    assert clock.steps == [_SERVER_NOW_S + 3600.0]


def test_a_restart_keeps_a_browser_verdict_against_the_clock(tmp_path: Path) -> None:
    """Unknown sync state is trusted by default, but not after a browser found it far off."""
    state_path = tmp_path / "clock_state.json"
    clock = _Clock(synchronized=None)
    clock.corrector(state_path=state_path).report(_HOUR_AHEAD_MS)

    assert clock.corrector(state_path=state_path).clock_trusted() is False


class _Libc:
    """``ctypes.CDLL(None)`` whose ``adjtimex`` returns a fixed clock state."""

    def __init__(self, state: int) -> None:
        self._state = state

    def adjtimex(self, _timex: object) -> int:
        return self._state


def _with_libc(monkeypatch: pytest.MonkeyPatch, cdll: Callable[..., object]) -> None:
    monkeypatch.setattr(
        browser_clock,
        "ctypes",
        SimpleNamespace(CDLL=cdll, create_string_buffer=ctypes.create_string_buffer),
    )


# adjtimex(2): TIME_OK=0, TIME_INS=1, TIME_DEL=2, TIME_OOP=3, TIME_WAIT=4, TIME_ERROR=5.
@pytest.mark.parametrize(
    ("state", "synchronized"),
    [(0, True), (4, True), (5, False), (-1, None)],
    ids=["time-ok", "time-wait", "time-error", "call-failed"],
)
def test_kernel_sync_state_follows_adjtimex(
    monkeypatch: pytest.MonkeyPatch, state: int, synchronized: bool | None
) -> None:
    _with_libc(monkeypatch, lambda *_args, **_kwargs: _Libc(state))

    assert kernel_clock_synchronized() is synchronized


@pytest.mark.parametrize("error", [OSError("no libc"), AttributeError("adjtimex")])
def test_kernel_sync_state_is_unknown_without_adjtimex(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def _no_adjtimex(*_args: object, **_kwargs: object) -> object:
        raise error

    _with_libc(monkeypatch, _no_adjtimex)

    assert kernel_clock_synchronized() is None


def test_kernel_sync_state_is_unknown_off_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_clock, "sys", SimpleNamespace(platform="darwin"))

    assert kernel_clock_synchronized() is None


@pytest.mark.skipif(sys.platform != "linux", reason="adjtimex is Linux-only")
def test_kernel_sync_state_is_read_without_privileges() -> None:
    # A read-only adjtimex call succeeds for any user, so the state is known.
    assert isinstance(kernel_clock_synchronized(), bool)


# -- route ----------------------------------------------------------------------


class _RunTimes:
    """Stands in for ``RunTimeCorrector.correct``: notes the zone it would use."""

    def __init__(self, preferences: UiPreferencesService) -> None:
        self.preferences = preferences
        self.corrected: list[str] = []
        self.zones_seen: list[str | None] = []

    def correct(self) -> list[str]:
        self.zones_seen.append(self.preferences.time_zone)
        return self.corrected


@pytest.fixture
def _clock_client(fake_state):
    from vibesensor.web.browser_clock import create_browser_clock_routes

    clock = _Clock()
    run_times = _RunTimes(fake_state.ui_preferences)
    app = FastAPI()
    corrector = clock.corrector(after_report=run_times.correct)
    app.include_router(create_browser_clock_routes(corrector, fake_state.ui_preferences))
    with TestClient(app) as client:
        yield client, clock, fake_state.ui_preferences, run_times


def test_route_steps_the_clock_and_stores_the_browser_time_zone(_clock_client) -> None:
    client, clock, preferences, run_times = _clock_client
    run_times.corrected = ["run-1", "run-2"]

    response = client.post(
        "/api/system/browser-clock",
        json={"epoch_ms": _HOUR_AHEAD_MS, "time_zone": "Europe/Amsterdam"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "action": "stepped",
        "offset_s": 3600.0,
        "time_zone": "Europe/Amsterdam",
        # The UI reloads History when runs were re-dated.
        "runs_corrected": 2,
    }
    assert clock.steps == [_SERVER_NOW_S + 3600.0]
    assert preferences.time_zone == "Europe/Amsterdam"
    # The runs are re-dated in the zone this report brought, not the old one.
    assert run_times.zones_seen == ["Europe/Amsterdam"]


def test_route_keeps_the_stored_zone_when_the_browser_reports_an_unknown_one(
    _clock_client,
) -> None:
    client, _clock, preferences, _run_times = _clock_client
    preferences.set_time_zone("Europe/Amsterdam")

    response = client.post(
        "/api/system/browser-clock",
        json={"epoch_ms": int(_SERVER_NOW_S * 1000), "time_zone": "Mars/Olympus_Mons"},
    )

    assert response.status_code == 200
    assert response.json()["action"] == "within_threshold"
    assert response.json()["time_zone"] == "Europe/Amsterdam"
    assert response.json()["runs_corrected"] == 0


def test_route_steps_the_clock_when_the_time_zone_cannot_be_saved(tmp_path: Path) -> None:
    """A history DB that opened write-disabled must not keep the Pi on a wrong clock."""
    from vibesensor.history.history_db import HistoryDB
    from vibesensor.settings.services import build_settings_services
    from vibesensor.web.browser_clock import create_browser_clock_routes

    db = HistoryDB(create_corrupted_history_db(tmp_path))
    try:
        assert db.corruption_detected is True
        preferences = build_settings_services(db.settings_store()).ui_preferences
        clock = _Clock()
        app = FastAPI()
        app.include_router(create_browser_clock_routes(clock.corrector(), preferences))
        with TestClient(app) as client:
            response = client.post(
                "/api/system/browser-clock",
                json={"epoch_ms": _HOUR_AHEAD_MS, "time_zone": "Europe/Amsterdam"},
            )
    finally:
        db.close()

    assert response.status_code == 200
    assert response.json() == {
        "action": "stepped",
        "offset_s": 3600.0,
        # Not saved, so not used: the stored (here no) zone stays.
        "time_zone": None,
        "runs_corrected": 0,
    }
    assert clock.steps == [_SERVER_NOW_S + 3600.0]
