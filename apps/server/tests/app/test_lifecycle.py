"""LifecycleManager: startup, supervision, the UDP transport and a graceful shutdown."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, create_autospec

import pytest
from test_support.polling import async_wait_until

import vibesensor.app.lifecycle as lifecycle_module
from vibesensor.app.lifecycle import (
    SHUTDOWN_ANALYSIS_TIMEOUT_S,
    SHUTDOWN_BUDGET_S,
    LifecycleManager,
    LifecycleRuntime,
)
from vibesensor.clock.run_times import RunTimeCorrector
from vibesensor.health.state import RuntimeHealthState
from vibesensor.history.history_db import HistoryDB
from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.ingest.udp_control_tx import UDPControlPlane
from vibesensor.live.broadcaster import LiveBroadcaster
from vibesensor.live.processing_loop import ProcessingLoop, ProcessingLoopState
from vibesensor.live.processor import SignalProcessor
from vibesensor.power.monitor import PowerMonitor
from vibesensor.recording.raw_capture_writer import RunRawCaptureWriter
from vibesensor.recording.recorder import RunRecorder
from vibesensor.speed.gps_speed import GPSSpeedMonitor
from vibesensor.speed.obd.service import ObdService
from vibesensor.updates.firmware.esp_flash_manager import EspFlashManager
from vibesensor.updates.manager import UpdateManager


def _spec(cls: type, **attrs: object) -> Any:
    """An instance mock that rejects calls and reads of attributes *cls* does not have.

    Not ``spec_set``: attributes a class sets in ``__init__`` (``raw_capture``,
    ``state``, ``job_task``) are not part of its spec and are set here.
    """
    mock = create_autospec(cls, instance=True)
    for name, value in attrs.items():
        setattr(mock, name, value)
    return mock


def _make_runtime(tmp_path: Path, started: list[str]) -> LifecycleRuntime:
    """A lifecycle runtime whose services record that they started and then park."""

    def _parking(name: str) -> AsyncMock:
        async def _run(*args, **kwargs) -> None:
            started.append(name)
            await asyncio.Event().wait()

        return AsyncMock(side_effect=_run)

    async def _recover() -> None:
        started.append("update-startup-recover")

    return LifecycleRuntime(
        health_state=RuntimeHealthState(),
        history_db_path=tmp_path / "history.db",
        udp_data_host="0.0.0.0",
        udp_data_port=9000,
        shutdown_analysis_timeout_s=5.0,
        registry=_spec(SensorRegistry),
        processor=_spec(SignalProcessor),
        ingest_diagnostics=IngestDiagnosticsCollector(),
        control_plane=_spec(UDPControlPlane),
        processing_loop=_spec(
            ProcessingLoop, run=_parking("processing-loop"), state=ProcessingLoopState()
        ),
        ws_broadcaster=_spec(LiveBroadcaster, run=_parking("ws-broadcast")),
        run_recorder=_spec(
            RunRecorder,
            run=_parking("metrics-log"),
            raw_capture=_spec(RunRawCaptureWriter),
            shutdown_report=MagicMock(return_value=SimpleNamespace(completed=True)),
        ),
        gps_monitor=_spec(GPSSpeedMonitor, run=_parking("gps-speed")),
        gpsd_port=2947,
        obd_runner=_spec(ObdService, run=_parking("obd-speed")),
        update_manager=_spec(
            UpdateManager, startup_recover=AsyncMock(side_effect=_recover), job_task=None
        ),
        esp_flash_manager=_spec(EspFlashManager, job_task=None),
        history_db=_spec(HistoryDB),
        run_times=_spec(RunTimeCorrector, watch=_parking("clock-watch")),
        power_monitor=_spec(PowerMonitor, run=_parking("power-watch")),
    )


def _fail_on_process_exit(reason: str) -> None:
    """The real ``exit_process`` would end the pytest process."""
    raise AssertionError(f"the server would have ended its process: {reason}")


class _Harness:
    """A ``LifecycleManager`` on parked services; ``running()`` always stops it."""

    def __init__(self, tmp_path: Path) -> None:
        self.started: list[str] = []
        self.runtime = _make_runtime(tmp_path, self.started)
        self.health = self.runtime.health_state
        self.start_udp_receiver = AsyncMock(return_value=(None, None))
        self.exit_process: Callable[[str], None] = _fail_on_process_exit

    def build(self) -> LifecycleManager:
        return LifecycleManager(
            runtime=self.runtime,
            start_udp_receiver=self.start_udp_receiver,
            exit_process=self.exit_process,
        )

    @contextlib.asynccontextmanager
    async def running(self) -> AsyncIterator[LifecycleManager]:
        lifecycle = self.build()
        await lifecycle.start()
        try:
            yield lifecycle
        finally:
            await lifecycle.stop()


@pytest.fixture
def harness(tmp_path: Path) -> _Harness:
    return _Harness(tmp_path)


async def _wait_until(predicate: Callable[[], bool]) -> None:
    """Yield to the loop until *predicate* holds; bounded by time, not loop turns."""
    assert await async_wait_until(predicate, timeout_s=10.0, step_s=0.001), "condition not met"


# --- startup ---


@pytest.mark.asyncio
async def test_start_reaches_ready_and_runs_every_service(harness: _Harness) -> None:
    async with harness.running():
        await _wait_until(lambda: len(harness.started) >= 8)

        assert harness.health.startup_state == "ready"
        assert harness.health.startup_phase == "ready"
        # Which services run, not the order they happen to start in.
        assert sorted(harness.started) == [
            "clock-watch",
            "gps-speed",
            "metrics-log",
            "obd-speed",
            "power-watch",
            "processing-loop",
            "update-startup-recover",
            "ws-broadcast",
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "startup_state"),
    [(RuntimeError("boom"), "failed"), (TypeError("bad wiring"), "starting")],
    ids=["operational", "programmer-error"],
)
async def test_a_failing_phase_is_named_and_raised(
    harness: _Harness, error: Exception, startup_state: str
) -> None:
    harness.runtime.control_plane.start = AsyncMock(side_effect=error)
    lifecycle = harness.build()
    try:
        with pytest.raises(type(error), match=str(error)):
            await lifecycle.start()

        assert harness.health.startup_state == startup_state
        assert harness.health.startup_phase == "control_plane"
    finally:
        await lifecycle.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("free_mb", "warnings"),
    [
        (50, ["low disk space: 50MB free on {data_dir}"]),
        (500, []),
        (OSError("disk unavailable"), []),
    ],
    ids=["low", "enough", "unreadable"],
)
async def test_start_warns_about_a_nearly_full_data_disk(
    harness: _Harness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    free_mb: int | OSError,
    warnings: list[str],
) -> None:
    def _disk_usage(path: Path) -> SimpleNamespace:
        assert path == tmp_path
        if isinstance(free_mb, OSError):
            raise free_mb
        return SimpleNamespace(free=free_mb * 1024 * 1024)

    monkeypatch.setattr("vibesensor.app.lifecycle.shutil.disk_usage", _disk_usage)

    async with harness.running():
        assert harness.health.startup_warnings == [w.format(data_dir=tmp_path) for w in warnings]


# --- supervision ---


class _FailingConsumer:
    async def process_queue(self) -> None:
        raise KeyError("odd datagram")


@pytest.fixture
def _no_restart_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    original_sleep = asyncio.sleep

    async def _fast_sleep(delay: float) -> None:
        await original_sleep(0)

    monkeypatch.setattr("vibesensor.app.background_tasks.anyio.sleep", _fast_sleep)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_no_restart_delay")
@pytest.mark.parametrize("task_name", ["udp-data-consumer", "metrics-log", "processing-loop"])
async def test_critical_task_that_keeps_failing_ends_the_process(
    harness: _Harness, task_name: str
) -> None:
    """Ingest, processing and sample persistence are not left dead behind a running server."""
    failing = AsyncMock(side_effect=ValueError("bad row"))
    if task_name == "udp-data-consumer":
        harness.start_udp_receiver.return_value = (MagicMock(), _FailingConsumer())
    elif task_name == "metrics-log":
        harness.runtime.run_recorder.run = failing
    else:
        harness.runtime.processing_loop.run = failing
    exits: list[str] = []
    harness.exit_process = exits.append

    async with harness.running():
        await _wait_until(lambda: bool(exits))

    assert exits == [f"Critical task {task_name} keeps failing"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("_no_restart_delay")
async def test_live_view_task_that_keeps_failing_is_retried_without_ending_the_process(
    harness: _Harness,
) -> None:
    ws_run = harness.runtime.ws_broadcaster.run = AsyncMock(side_effect=RuntimeError("ws boom"))
    exits: list[str] = []
    harness.exit_process = exits.append
    failures = harness.health.background_task_failures

    async with harness.running():
        # Each failure is listed under the task's health name until its retry starts.
        await _wait_until(
            lambda: ws_run.await_count >= 10 and failures.get("ws-broadcast") == "ws boom"
        )

    assert exits == []


def _watchdog_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == "liveness-watchdog"]


@pytest.mark.asyncio
async def test_liveness_watchdog_runs_from_ready_until_stop(harness: _Harness) -> None:
    assert _watchdog_threads() == []

    async with harness.running() as lifecycle:
        assert len(_watchdog_threads()) == 1
        assert "loop-heartbeat" in lifecycle.tasks

    assert _watchdog_threads() == []


# --- UDP transport ---


class _FakeConsumer:
    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def process_queue(self) -> None:
        self.started.set()
        await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_udp_receiver_gets_the_runtime_wiring_and_its_consumer_runs(
    harness: _Harness,
) -> None:
    consumer = _FakeConsumer()
    harness.start_udp_receiver.return_value = (MagicMock(), consumer)
    runtime = harness.runtime

    async with harness.running() as lifecycle:
        await asyncio.wait_for(consumer.started.wait(), timeout=1.0)
        assert "udp-data-consumer" in lifecycle.tasks

    harness.start_udp_receiver.assert_awaited_once_with(
        host="0.0.0.0",
        port=9000,
        registry=runtime.registry,
        processor=runtime.processor,
        raw_capture_sink=runtime.run_recorder.raw_capture,
        ingest_diagnostics=runtime.ingest_diagnostics,
        sync_clock_now=runtime.control_plane.send_sync_clock,
    )


# --- shutdown ---


@pytest.mark.asyncio
async def test_stop_closes_each_resource_once_and_ends_every_task(harness: _Harness) -> None:
    transport = MagicMock()
    harness.start_udp_receiver.return_value = (transport, None)
    lifecycle = harness.build()
    await lifecycle.start()
    await _wait_until(lambda: len(harness.started) >= 8)

    await lifecycle.stop()

    assert lifecycle.tasks == []
    harness.runtime.run_recorder.shutdown_report.assert_called_once_with(5.0)
    harness.runtime.history_db.close.assert_called_once()

    await lifecycle.stop()
    transport.close.assert_called_once_with()


@pytest.mark.asyncio
async def test_stop_immediately_after_start_does_not_hang(harness: _Harness) -> None:
    """Shutdown before the background services first run must not wedge close()."""
    lifecycle = harness.build()
    await lifecycle.start()

    async with asyncio.timeout(5.0):
        await lifecycle.stop()

    assert lifecycle.tasks == []


@pytest.mark.asyncio
async def test_a_transport_that_fails_to_close_does_not_stop_the_shutdown(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    transport = MagicMock()
    transport.close.side_effect = OSError("close boom")
    harness.start_udp_receiver.return_value = (transport, None)

    async with harness.running():
        pass

    assert "Error closing data transport" in caplog.text
    harness.runtime.history_db.close.assert_called_once()


@pytest.mark.asyncio
async def test_stop_cancels_a_running_update_and_ignores_finished_jobs(harness: _Harness) -> None:
    update = asyncio.create_task(asyncio.sleep(100), name="system-update")
    finished_flash = asyncio.create_task(asyncio.sleep(0), name="esp-flash")
    await finished_flash
    harness.runtime.update_manager.job_task = update
    harness.runtime.esp_flash_manager.job_task = finished_flash

    await harness.build().stop()

    assert update.cancelled()
    assert not finished_flash.cancelled()


@pytest.mark.asyncio
async def test_stop_logs_a_job_that_outlives_its_cancellation(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def _stubborn_job() -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await asyncio.Event().wait()

    monkeypatch.setattr(lifecycle_module, "_MANAGED_JOB_CANCEL_TIMEOUT_S", 0.01)
    job = asyncio.create_task(_stubborn_job(), name="system-update")
    await asyncio.sleep(0)
    harness.runtime.update_manager.job_task = job
    try:
        with caplog.at_level(logging.WARNING):
            await harness.build().stop()

        assert "stop completed with lingering tasks: ['system-update']" in caplog.text
        harness.runtime.history_db.close.assert_called_once()
    finally:
        job.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await job


def test_shutdown_budgets_fit_inside_the_systemd_stop_timeout() -> None:
    """systemd SIGKILLs at TimeoutStopSec; a graceful stop must be done before that."""
    unit = Path(__file__).resolve().parents[2] / "systemd" / "vibesensor.service"
    stop_timeout_s = next(
        float(line.partition("=")[2])
        for line in unit.read_text(encoding="utf-8").splitlines()
        if line.startswith("TimeoutStopSec=")
    )

    assert stop_timeout_s - SHUTDOWN_BUDGET_S >= 2.0
    assert LifecycleRuntime.__dataclass_fields__["shutdown_analysis_timeout_s"].default == (
        SHUTDOWN_ANALYSIS_TIMEOUT_S
    )
