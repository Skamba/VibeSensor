"""LifecycleManager startup phase sequencing (#1448) and UDP transport start/cleanup."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, create_autospec

import pytest
from test_support.runtime_lifecycle import fail_on_process_exit

from vibesensor.app.lifecycle import LifecycleManager, LifecycleRuntime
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


def _make_runtime(started: list[str]) -> LifecycleRuntime:
    """Build a lifecycle runtime whose services record that they started and then park."""

    def _parking(name: str) -> AsyncMock:
        async def _run(*args, **kwargs) -> None:
            started.append(name)
            await asyncio.Event().wait()

        return AsyncMock(side_effect=_run)

    async def _recover() -> None:
        started.append("update-startup-recover")

    processing_loop = _spec(ProcessingLoop, run=_parking("processing-loop"))
    processing_loop.state = ProcessingLoopState()
    return LifecycleRuntime(
        health_state=RuntimeHealthState(),
        history_db_path=None,
        udp_data_host="0.0.0.0",
        udp_data_port=9000,
        shutdown_analysis_timeout_s=5.0,
        registry=_spec(SensorRegistry),
        processor=_spec(SignalProcessor),
        ingest_diagnostics=IngestDiagnosticsCollector(),
        control_plane=_spec(UDPControlPlane),
        processing_loop=processing_loop,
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


def _lifecycle(runtime: LifecycleRuntime, start_udp_receiver: AsyncMock) -> LifecycleManager:
    return LifecycleManager(
        runtime=runtime,
        start_udp_receiver=start_udp_receiver,
        exit_process=fail_on_process_exit,
    )


async def _settle(started: list[str], expected: int) -> None:
    for _ in range(50):
        if len(started) >= expected:
            return
        await asyncio.sleep(0)
    raise AssertionError(f"only started {started}")


class TestStartupPhases:
    """Cover startup success/failure outcomes without pinning internal phase plumbing."""

    @pytest.mark.asyncio
    async def test_marks_ready_on_success_and_starts_runtime_tasks(self) -> None:
        """Successful startup reaches ready state and starts the expected background tasks."""
        started: list[str] = []
        runtime = _make_runtime(started)
        lifecycle = _lifecycle(runtime, AsyncMock(return_value=(None, None)))
        await lifecycle.start()
        try:
            await _settle(started, 8)
            assert runtime.health_state.startup_state == "ready"
            assert runtime.health_state.startup_phase == "ready"
            # Which services run, not the order they happen to start in.
            assert sorted(started) == [
                "clock-watch",
                "gps-speed",
                "metrics-log",
                "obd-speed",
                "power-watch",
                "processing-loop",
                "update-startup-recover",
                "ws-broadcast",
            ]
        finally:
            await lifecycle.stop()

    @pytest.mark.asyncio
    async def test_stop_immediately_after_start_does_not_hang(self) -> None:
        """Shutdown before the background services first run must not wedge close()."""
        started: list[str] = []
        lifecycle = _lifecycle(_make_runtime(started), AsyncMock(return_value=(None, None)))
        await lifecycle.start()

        async with asyncio.timeout(5.0):
            await lifecycle.stop()

        assert lifecycle.tasks == []

    @pytest.mark.asyncio
    async def test_marks_failed_on_exception(self) -> None:
        """Health state records the failing phase on exception."""
        runtime = _make_runtime([])
        runtime.control_plane.start = AsyncMock(side_effect=RuntimeError("boom"))
        lifecycle = _lifecycle(runtime, AsyncMock(return_value=(None, None)))
        try:
            with pytest.raises(RuntimeError, match="boom"):
                await lifecycle.start()

            assert runtime.health_state.startup_state == "failed"
            assert runtime.health_state.startup_phase == "control_plane"
        finally:
            await lifecycle.stop()

    @pytest.mark.asyncio
    async def test_type_error_propagates_without_operational_wrapping(self) -> None:
        runtime = _make_runtime([])
        runtime.control_plane.start = AsyncMock(side_effect=TypeError("bad startup wiring"))
        lifecycle = _lifecycle(runtime, AsyncMock(return_value=(None, None)))
        try:
            with pytest.raises(TypeError, match="bad startup wiring"):
                await lifecycle.start()

            assert runtime.health_state.startup_state != "failed"
        finally:
            await lifecycle.stop()


class _FakeConsumer:
    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def process_queue(self) -> None:
        self.started.set()
        await asyncio.Event().wait()


class TestUdpTransport:
    """UDP receiver startup wiring and shutdown cleanup."""

    @pytest.mark.asyncio
    async def test_startup_passes_runtime_wiring_and_runs_consumer_task(self) -> None:
        runtime = _make_runtime([])
        consumer = _FakeConsumer()
        start_udp_receiver = AsyncMock(return_value=(MagicMock(), consumer))
        lifecycle = _lifecycle(runtime, start_udp_receiver)

        await lifecycle.start()
        try:
            await asyncio.wait_for(consumer.started.wait(), timeout=1.0)
            assert "udp-data-consumer" in lifecycle.tasks
            start_udp_receiver.assert_awaited_once_with(
                host="0.0.0.0",
                port=9000,
                registry=runtime.registry,
                processor=runtime.processor,
                raw_capture_sink=runtime.run_recorder.raw_capture,
                ingest_diagnostics=runtime.ingest_diagnostics,
                sync_clock_now=runtime.control_plane.send_sync_clock,
            )
        finally:
            await lifecycle.stop()

    @pytest.mark.asyncio
    async def test_stop_closes_transport_once(self) -> None:
        transport = MagicMock()
        started: list[str] = []
        lifecycle = _lifecycle(_make_runtime(started), AsyncMock(return_value=(transport, None)))

        await lifecycle.start()
        await _settle(started, 6)
        await lifecycle.stop()
        await lifecycle.stop()

        transport.close.assert_called_once_with()

    @pytest.mark.asyncio
    async def test_stop_logs_transport_close_error(self, caplog: pytest.LogCaptureFixture) -> None:
        transport = MagicMock()
        transport.close.side_effect = OSError("close boom")
        started: list[str] = []
        lifecycle = _lifecycle(_make_runtime(started), AsyncMock(return_value=(transport, None)))
        await lifecycle.start()
        await _settle(started, 6)

        with caplog.at_level(logging.WARNING):
            await lifecycle.stop()

        assert "Error closing data transport" in caplog.text

    @pytest.mark.asyncio
    async def test_stop_without_start_is_noop_for_transport(self) -> None:
        start_udp_receiver = AsyncMock()
        lifecycle = _lifecycle(_make_runtime([]), start_udp_receiver)

        await lifecycle.stop()

        start_udp_receiver.assert_not_awaited()
