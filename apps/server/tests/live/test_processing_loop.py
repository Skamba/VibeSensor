"""Behavioral tests for ProcessingLoop – failure counting, backoff, and mismatch detection."""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from typing import Any
from unittest.mock import create_autospec, patch

import pytest

from vibesensor.common.exceptions import ProcessingError
from vibesensor.ingest.protocol_messages import HelloMessage
from vibesensor.ingest.protocol_packing import pack_ack_sync_clock
from vibesensor.ingest.protocol_parsing import parse_cmd
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.ingest.udp_control_tx import UDPControlPlane
from vibesensor.live.processing_loop import (
    CLOCK_SYNC_INTERVAL_S,
    MAX_CONSECUTIVE_FAILURES,
    MAX_FATAL_BACKOFF_CYCLES,
    ProcessingFailureCategory,
    ProcessingHealth,
    ProcessingLoop,
    ProcessingLoopState,
    ProcessingTickFailure,
    ProcessingTickRunner,
)
from vibesensor.live.processor import SignalProcessor
from vibesensor.live.runtime_failures import ProcessingLoopFailure

# ---------------------------------------------------------------------------
# Minimal stubs
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _StubRecord:
    sample_rate_hz: int = 800
    frame_samples: int = 1024


class _StubRegistry:
    def __init__(self, sensors: dict | None = None) -> None:
        self._sensors: dict[str, _StubRecord] = sensors or {}

    def evict_stale(self) -> None:
        pass

    def active_sensor_ids(self) -> list[str]:
        return list(self._sensors.keys())

    def get(self, sensor_id: str) -> _StubRecord | None:
        return self._sensors.get(sensor_id)


class _StubProcessor:
    def __init__(self, *, fail_count: int = 0) -> None:
        self._fail_count = fail_count
        self._call_count = 0
        self.compute_all_calls = 0
        self.compute_call_args: list[tuple[list[str], dict[str, int]]] = []
        self.evict_calls: list[set[str]] = []

    def sensors_with_recent_data(self, sensor_ids: list[str], max_age_s: float = 3.0) -> list[str]:
        return list(sensor_ids)

    def compute_all(
        self,
        sensor_ids: list[str],
        sample_rates_hz: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        self._call_count += 1
        self.compute_all_calls += 1
        self.compute_call_args.append((list(sensor_ids), dict(sample_rates_hz or {})))
        if self._call_count <= self._fail_count:
            raise ProcessingError("stub compute_all failure")
        return {}

    def evict_sensors(self, active: set[str]) -> None:
        self.evict_calls.append(set(active))


class _StubControlPlane:
    def __init__(self) -> None:
        self.broadcast_calls = 0

    def broadcast_sync_clock(self) -> int:
        self.broadcast_calls += 1
        return 1


def _make_loop(
    *,
    processor: Any = None,
    registry: Any = None,
    sample_rate_hz: int = 800,
    fft_n: int = 2048,
    fft_update_hz: int = 10,
    control_plane: Any = None,
) -> tuple[ProcessingLoop, ProcessingLoopState]:
    state = ProcessingLoopState()
    proc = processor if processor is not None else _StubProcessor()
    reg = registry if registry is not None else _StubRegistry()
    loop = ProcessingLoop(
        state=state,
        fft_update_hz=fft_update_hz,
        sample_rate_hz=sample_rate_hz,
        fft_n=fft_n,
        registry=reg,
        processor=proc,
        control_plane=control_plane,
    )
    return loop, state


def _make_tick_runner(
    *,
    processor: Any = None,
    registry: Any = None,
    sample_rate_hz: int = 800,
    fft_n: int = 2048,
    control_plane: Any = None,
) -> tuple[ProcessingTickRunner, ProcessingLoopState]:
    state = ProcessingLoopState()
    proc = processor if processor is not None else _StubProcessor()
    reg = registry if registry is not None else _StubRegistry()
    runner = ProcessingTickRunner(
        state=state,
        sample_rate_hz=sample_rate_hz,
        fft_n=fft_n,
        registry=reg,
        processor=proc,
        control_plane=control_plane,
    )
    return runner, state


# ---------------------------------------------------------------------------
# Run helper for one-loop public-behavior tests
# ---------------------------------------------------------------------------


async def _run_loop(loop: ProcessingLoop, *, max_ticks: int) -> None:
    """Run *loop.run()* for *max_ticks* sleep calls, then raise CancelledError."""
    tick_count = 0
    original_sleep = asyncio.sleep

    async def _counting_sleep(delay: float) -> None:
        nonlocal tick_count
        tick_count += 1
        if tick_count >= max_ticks:
            raise asyncio.CancelledError
        await original_sleep(0)

    with patch("anyio.sleep", _counting_sleep):
        with pytest.raises(asyncio.CancelledError):
            await loop.run()


async def _capture_first_delay(
    loop: ProcessingLoop,
    *,
    monotonic_points: tuple[float, float],
) -> float:
    captured_delays: list[float] = []
    monotonic_values = iter(monotonic_points)
    final_value = monotonic_points[-1]

    async def _recording_sleep(delay: float) -> None:
        captured_delays.append(delay)
        raise asyncio.CancelledError

    def _fake_monotonic() -> float:
        return next(monotonic_values, final_value)

    with patch(
        "vibesensor.live.processing_loop.time.monotonic",
        side_effect=_fake_monotonic,
    ):
        with patch("vibesensor.live.processing_loop.anyio.sleep", _recording_sleep):
            with pytest.raises(asyncio.CancelledError):
                await loop.run()

    assert captured_delays
    return captured_delays[0]


# ---------------------------------------------------------------------------
# Failure tracking and backoff tests
# ---------------------------------------------------------------------------


class TestProcessingLoopFailureTracking:
    """Cover failure accounting, fatal backoff, and recovery transitions in the loop state."""

    @pytest.mark.asyncio
    async def test_single_failure_records_category_and_count(self) -> None:
        """A single processing tick failure records category and increments failure count."""
        processor = _StubProcessor(fail_count=1)
        loop, state = _make_loop(processor=processor)

        await _run_loop(loop, max_ticks=1)

        assert state.processing_failure_count == 1
        assert state.last_failure_category == "compute_all"
        assert state.processing_state == ProcessingHealth.DEGRADED

    @pytest.mark.asyncio
    async def test_fatal_backoff_triggers_at_max_consecutive_failures(self) -> None:
        """After MAX_CONSECUTIVE_FAILURES failures the state transitions to FATAL."""
        processor = _StubProcessor(fail_count=MAX_CONSECUTIVE_FAILURES + 10)
        loop, state = _make_loop(processor=processor)

        # tick_count=MAX_CONSECUTIVE_FAILURES fires at the fatal backoff sleep
        await _run_loop(loop, max_ticks=MAX_CONSECUTIVE_FAILURES)

        assert state.processing_state == ProcessingHealth.FATAL
        assert state.processing_failure_count == MAX_CONSECUTIVE_FAILURES
        assert state.processing_failure_categories.get("compute_all", 0) == MAX_CONSECUTIVE_FAILURES

    @pytest.mark.asyncio
    async def test_recovery_to_ok_after_backoff(self) -> None:
        """State resets to OK after backoff sleep completes and a successful tick runs."""
        # 25 failures → backoff sleep (ticks 1-24 = delay sleeps, tick 25 = backoff sleep)
        # backoff sleep completes → consecutive_failures = 0, state = DEGRADED
        # tick 26 = delay sleep after failure 25's iteration end
        # iteration 26 = success → state = OK
        # tick 27 fires at delay sleep of success tick → CancelledError
        processor = _StubProcessor(fail_count=MAX_CONSECUTIVE_FAILURES)
        loop, state = _make_loop(processor=processor)

        await _run_loop(loop, max_ticks=MAX_CONSECUTIVE_FAILURES + 2)

        assert state.processing_state == ProcessingHealth.OK
        assert state.tick_count == 1
        assert state.last_failure_category == "compute_all"

    @pytest.mark.asyncio
    async def test_persistent_failures_escalate_after_fatal_backoff_cycles(self) -> None:
        processor = _StubProcessor(
            fail_count=(MAX_CONSECUTIVE_FAILURES * MAX_FATAL_BACKOFF_CYCLES) + 5,
        )
        loop, state = _make_loop(processor=processor)
        original_sleep = asyncio.sleep

        async def _fast_sleep(delay: float) -> None:
            await original_sleep(0)

        with patch("anyio.sleep", _fast_sleep):
            with pytest.raises(ProcessingLoopFailure, match="Processing loop remained unhealthy"):
                await loop.run()

        expected_failures = MAX_CONSECUTIVE_FAILURES * MAX_FATAL_BACKOFF_CYCLES
        assert state.processing_state == ProcessingHealth.FATAL
        assert state.processing_failure_count == expected_failures
        assert state.last_failure_category == "compute_all"
        assert state.processing_failure_categories == {"compute_all": expected_failures}

    @pytest.mark.asyncio
    async def test_programmer_bug_propagates_from_ingress_state(self) -> None:
        """Unexpected runtime bugs in ingress state should now fail explicitly."""
        mock_proc = create_autospec(SignalProcessor, instance=True)
        mock_proc.sensors_with_recent_data.return_value = []
        mock_proc.evict_sensors.return_value = None
        mock_registry = create_autospec(SensorRegistry, instance=True)
        mock_registry.active_sensor_ids.side_effect = RuntimeError("unexpected boom")
        loop, state = _make_loop(processor=mock_proc, registry=mock_registry)

        with pytest.raises(RuntimeError, match="unexpected boom"):
            await _run_loop(loop, max_ticks=1)

        assert state.processing_failure_count == 0

    @pytest.mark.asyncio
    async def test_failure_message_is_truncated_at_limit(self) -> None:
        """Long exception messages are truncated to _MAX_FAILURE_MESSAGE_LEN."""
        long_msg = "x" * 300
        mock_proc = create_autospec(SignalProcessor, instance=True)
        mock_proc.sensors_with_recent_data.return_value = []
        mock_proc.compute_all.side_effect = ProcessingError(long_msg)
        mock_proc.evict_sensors.return_value = None
        mock_registry = create_autospec(SensorRegistry, instance=True)
        mock_registry.active_sensor_ids.return_value = []
        loop, state = _make_loop(processor=mock_proc, registry=mock_registry)

        await _run_loop(loop, max_ticks=1)

        assert state.last_failure_message is not None
        # Cut to _MAX_FAILURE_MESSAGE_LEN (240) with the ellipsis included.
        assert state.last_failure_message == "x" * 237 + "..."


# ---------------------------------------------------------------------------
# Tick-runner mismatch detection and public loop cadence tests
# ---------------------------------------------------------------------------


class TestProcessingLoopMismatchDetection:
    """Verify sync-clock handling and mismatch tracking without loop private methods."""

    @pytest.mark.asyncio
    async def test_sync_clock_uses_control_plane_broadcaster(self) -> None:
        """Sync-clock ticks use the public ProcessingTickRunner seam."""
        processor = _StubProcessor()
        control_plane = _StubControlPlane()
        runner, _state = _make_tick_runner(
            processor=processor,
            control_plane=control_plane,
        )

        await runner.run(sync_clock=True)

        assert control_plane.broadcast_calls == 1

    @pytest.mark.asyncio
    async def test_a_prompt_ack_to_the_periodic_sync_is_matched(self) -> None:
        """The sensor answers within a few ms; the ACK must find its exchange pending.

        Broadcast from a worker thread, the command left before it was marked as
        sent, so an ACK the event loop handled in between was dropped as unmatched.
        """
        loop = asyncio.get_running_loop()
        sensor = bytes.fromhex("aabbccddeeff")
        registry = SensorRegistry()
        registry.update_from_hello(
            HelloMessage(
                sensor_id=sensor,
                control_port=9010,
                sample_rate_hz=800,
                name="node",
                firmware_version="fw",
            ),
            ("127.0.0.1", 54000),
        )
        plane = UDPControlPlane(registry=registry, bind_host="127.0.0.1", bind_port=0)

        class _AnsweringTransport:
            """The sensor's ACK reaches the loop as soon as the command is sent."""

            def sendto(self, payload: bytes, _addr: tuple[str, int]) -> None:
                cmd_seq = parse_cmd(payload).cmd_seq
                device_us = 5_000_000
                ack = pack_ack_sync_clock(
                    sensor, cmd_seq, device_receive_us=device_us, device_send_us=device_us + 10
                )
                handled = threading.Event()

                def _deliver() -> None:
                    plane.protocol.datagram_received(ack, ("127.0.0.1", 9010))
                    handled.set()

                loop.call_soon_threadsafe(_deliver)
                if threading.current_thread() is not threading.main_thread():
                    # Off the loop the ACK can be handled before sendto returns.
                    assert handled.wait(2.0)

        plane.transport = _AnsweringTransport()  # type: ignore[assignment]
        runner, _state = _make_tick_runner(registry=registry, control_plane=plane)

        await runner.run(sync_clock=True)
        await asyncio.sleep(0)

        record = registry.get("aabbccddeeff")
        assert record is not None
        assert record.pending_sync_cmd_seq is None
        assert record.sync_offset_us is not None


class TestProcessingLoopCadence:
    @pytest.mark.asyncio
    async def test_success_delay_uses_low_load_fast_path_with_duty_cap(self) -> None:
        sensors = {f"sensor-{index}": _StubRecord() for index in range(5)}
        loop, _state = _make_loop(
            registry=_StubRegistry(sensors),
            fft_update_hz=4,
        )

        delay_s = await _capture_first_delay(
            loop,
            monotonic_points=(0.0, 0.04),
        )

        assert delay_s == pytest.approx(0.06)

    @pytest.mark.asyncio
    async def test_success_delay_keeps_base_interval_for_larger_active_set(self) -> None:
        sensors = {f"sensor-{index}": _StubRecord() for index in range(12)}
        loop, _state = _make_loop(
            registry=_StubRegistry(sensors),
            fft_update_hz=4,
        )

        delay_s = await _capture_first_delay(
            loop,
            monotonic_points=(0.0, 0.04),
        )

        assert delay_s == pytest.approx(0.25)

    @pytest.mark.asyncio
    async def test_success_delay_keeps_base_interval_when_idle(self) -> None:
        loop, _state = _make_loop(fft_update_hz=4)

        delay_s = await _capture_first_delay(
            loop,
            monotonic_points=(0.0, 0.01),
        )

        assert delay_s == pytest.approx(0.25)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("sensor_count", [0, 4, 12])
    async def test_clock_sync_runs_on_a_fixed_interval_whatever_the_tick_rate(
        self,
        monkeypatch: pytest.MonkeyPatch,
        sensor_count: int,
    ) -> None:
        # 4 sensors take the 10 Hz low-load fast path, 12 the 4 Hz base cadence.
        sensors = {f"sensor-{index}": _StubRecord() for index in range(sensor_count)}
        control_plane = _StubControlPlane()
        loop, _state = _make_loop(
            registry=_StubRegistry(sensors),
            fft_update_hz=4,
            control_plane=control_plane,
        )
        now = [100.0]
        run_for_s = 5.25 * CLOCK_SYNC_INTERVAL_S

        async def _clock_sleep(delay: float) -> None:
            now[0] += delay
            if now[0] - 100.0 >= run_for_s:
                raise asyncio.CancelledError

        monkeypatch.setattr("vibesensor.live.processing_loop.time.monotonic", lambda: now[0])
        monkeypatch.setattr("vibesensor.live.processing_loop.anyio.sleep", _clock_sleep)
        with pytest.raises(asyncio.CancelledError):
            await loop.run()

        assert control_plane.broadcast_calls == 5

    @pytest.mark.asyncio
    async def test_clock_sync_after_a_stalled_tick_does_not_burst(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A tick that stalls past several sync intervals is followed by one
        broadcast, then the normal 2 s spacing, not one broadcast per missed slot."""
        control_plane = _StubControlPlane()
        loop, _state = _make_loop(fft_update_hz=4, control_plane=control_plane)
        now = [100.0]
        broadcast_times: list[float] = []
        original_broadcast = control_plane.broadcast_sync_clock

        def _broadcast() -> int:
            broadcast_times.append(now[0])
            return original_broadcast()

        control_plane.broadcast_sync_clock = _broadcast  # type: ignore[method-assign]
        sleeps = [0]

        async def _clock_sleep(delay: float) -> None:
            sleeps[0] += 1
            # The third tick's work stalls the loop for 5 sync intervals.
            now[0] += delay + (5 * CLOCK_SYNC_INTERVAL_S if sleeps[0] == 3 else 0.0)
            if now[0] - 100.0 >= 20.0:
                raise asyncio.CancelledError

        monkeypatch.setattr("vibesensor.live.processing_loop.time.monotonic", lambda: now[0])
        monkeypatch.setattr("vibesensor.live.processing_loop.anyio.sleep", _clock_sleep)
        with pytest.raises(asyncio.CancelledError):
            await loop.run()

        spacings = [b - a for a, b in zip(broadcast_times, broadcast_times[1:], strict=False)]
        assert min(spacings) >= CLOCK_SYNC_INTERVAL_S, broadcast_times

    @pytest.mark.asyncio
    async def test_sample_rate_mismatch_logged_once(self) -> None:
        """Sample-rate mismatch for a sensor is recorded in state exactly once."""
        mismatched = _StubRecord(sample_rate_hz=400, frame_samples=1024)
        registry = _StubRegistry(sensors={"sess_a": mismatched})
        processor = _StubProcessor()
        runner, state = _make_tick_runner(
            processor=processor,
            registry=registry,
            sample_rate_hz=800,
        )

        await runner.run(sync_clock=False)
        await runner.run(sync_clock=False)

        assert "sess_a" in state.sample_rate_mismatch_logged
        assert len(state.sample_rate_mismatch_logged) == 1

    @pytest.mark.asyncio
    async def test_matching_sample_rate_not_logged(self) -> None:
        """Sensors whose sample_rate_hz matches the config are not flagged."""
        matching = _StubRecord(sample_rate_hz=800, frame_samples=1024)
        registry = _StubRegistry(sensors={"sess_b": matching})
        processor = _StubProcessor()
        runner, state = _make_tick_runner(
            processor=processor,
            registry=registry,
            sample_rate_hz=800,
        )

        await runner.run(sync_clock=False)

        assert len(state.sample_rate_mismatch_logged) == 0

    @pytest.mark.asyncio
    async def test_frame_size_mismatch_logged_once(self) -> None:
        """Frame-size larger than fft_n is recorded in state exactly once."""
        oversized = _StubRecord(sample_rate_hz=800, frame_samples=4096)
        registry = _StubRegistry(sensors={"sess_c": oversized})
        processor = _StubProcessor()
        runner, state = _make_tick_runner(
            processor=processor,
            registry=registry,
            fft_n=2048,
        )

        await runner.run(sync_clock=False)
        await runner.run(sync_clock=False)

        assert "sess_c" in state.frame_size_mismatch_logged
        assert len(state.frame_size_mismatch_logged) == 1

    @pytest.mark.asyncio
    async def test_frame_size_within_fft_n_not_logged(self) -> None:
        """Frame-size at or below fft_n is not flagged."""
        fine = _StubRecord(sample_rate_hz=800, frame_samples=2048)
        registry = _StubRegistry(sensors={"sess_d": fine})
        processor = _StubProcessor()
        runner, state = _make_tick_runner(
            processor=processor,
            registry=registry,
            fft_n=2048,
        )

        await runner.run(sync_clock=False)

        assert len(state.frame_size_mismatch_logged) == 0


class TestProcessingLoopCleanup:
    """Ensure eviction cleanup still runs around compute failures and disappearing sensors."""

    @pytest.mark.asyncio
    async def test_compute_all_failure_still_evicts_using_fresh_active_ids(self) -> None:
        class _RefreshingRegistry(_StubRegistry):
            def __init__(self) -> None:
                super().__init__(
                    sensors={
                        "stay": _StubRecord(sample_rate_hz=800, frame_samples=512),
                        "drop": _StubRecord(sample_rate_hz=800, frame_samples=512),
                    }
                )
                self._active_snapshots = [
                    ["stay", "drop"],
                    ["stay"],
                ]

            def active_sensor_ids(self) -> list[str]:
                if self._active_snapshots:
                    return self._active_snapshots.pop(0)
                return ["stay"]

        registry = _RefreshingRegistry()
        processor = _StubProcessor(fail_count=1)
        runner, _state = _make_tick_runner(
            processor=processor,
            registry=registry,
        )

        with pytest.raises(ProcessingTickFailure, match="stub compute_all failure") as exc_info:
            await runner.run(sync_clock=False)

        assert exc_info.value.category is ProcessingFailureCategory.COMPUTE_ALL
        assert processor.compute_call_args == [
            (
                ["stay", "drop"],
                {"stay": 800, "drop": 800},
            )
        ]
        assert processor.evict_calls == [{"stay"}]

    @pytest.mark.asyncio
    async def test_disappeared_sensor_is_skipped_before_compute_all(self) -> None:
        class _DisappearingRegistry(_StubRegistry):
            def __init__(self) -> None:
                super().__init__(
                    sensors={
                        "stay": _StubRecord(sample_rate_hz=800, frame_samples=512),
                        "gone": _StubRecord(sample_rate_hz=400, frame_samples=256),
                    }
                )

            def get(self, sensor_id: str) -> _StubRecord | None:
                if sensor_id == "gone":
                    return None
                return super().get(sensor_id)

        registry = _DisappearingRegistry()
        processor = _StubProcessor()
        runner, _state = _make_tick_runner(
            processor=processor,
            registry=registry,
        )

        await runner.run(sync_clock=False)

        assert processor.compute_call_args == [
            (
                ["stay"],
                {"stay": 800},
            )
        ]
        assert processor.evict_calls == [{"stay", "gone"}]


@pytest.mark.asyncio
async def test_an_evicted_sensor_leaves_the_ingest_diagnostics_too() -> None:
    """A sensor the registry evicts must not stay in the ingest diagnostics (and /api/health)
    for the life of the server: forged or one-off sensor ids would accumulate forever."""
    import time

    import numpy as np

    from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
    from vibesensor.ingest.protocol_packing import pack_data
    from vibesensor.ingest.udp_data_rx import DataDatagramProtocol

    registry = SensorRegistry()
    processor = SignalProcessor(
        sample_rate_hz=800, waveform_seconds=8, waveform_display_hz=100, fft_n=1024
    )
    diagnostics = IngestDiagnosticsCollector()
    proto = DataDatagramProtocol(registry, processor, ingest_diagnostics=diagnostics)
    long_ago_s = time.monotonic() - 1_000.0  # past the registry's 120 s retention
    recent_s = time.monotonic()
    for sensor_id, received_s in (("0000000000aa", long_ago_s), ("0000000000bb", recent_s)):
        proto._process_datagram(
            pack_data(bytes.fromhex(sensor_id), 1, 1, np.zeros((1, 3), np.int16)),
            ("10.4.0.9", 1),
            received_mono_s=received_s,
        )
    runner = ProcessingTickRunner(
        state=ProcessingLoopState(),
        sample_rate_hz=800,
        fft_n=1024,
        registry=registry,
        processor=processor,
        ingest_diagnostics=diagnostics,
    )

    await runner.run(sync_clock=False)

    assert [snapshot.sensor_id for snapshot in registry.sensor_snapshots()] == ["0000000000bb"]
    assert sorted(diagnostics.sensor_snapshots()) == ["0000000000bb"]
