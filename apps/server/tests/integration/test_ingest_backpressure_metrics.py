"""Deterministic ingest/backpressure diagnostics smoke.

This test protects product-risk signals, not throughput certification: UDP queue
age, ACK latency, WebSocket publish latency, raw-capture persistence, and runtime
health projection must stay observable under a bounded multi-sensor burst.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import cast
from unittest.mock import AsyncMock

import pytest
from test_support.clock_sync import complete_clock_sync
from test_support.core import wheel_hz
from test_support.ingest_pipeline import (
    FRAME_N,
    SAMPLE_RATE_HZ,
    build_processor,
    build_recorder,
    ready_health_state,
    wheel_fault_packet,
)
from test_support.polling import async_wait_until
from test_support.power import unknown_power
from test_support.speed import manual_speed, observed_speed
from test_support.udp_transports import DiscardTransport
from test_support.ws_hub import build_broadcaster, sent_json

from vibesensor.history.history_db import HistoryDB
from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
from vibesensor.ingest.protocol_packing import pack_hello
from vibesensor.ingest.protocol_parsing import parse_hello
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.ingest.udp_data_rx import DataDatagramProtocol
from vibesensor.live.broadcaster import LiveBroadcaster
from vibesensor.live.payload_types import LiveWsPayload
from vibesensor.live.processing_loop import ProcessingLoopState
from vibesensor.live.processor import SignalProcessor
from vibesensor.recording.recorder import RunRecorder
from vibesensor.speed.gps_speed import GPSSpeedMonitor
from vibesensor.speed.source_coordinator import SpeedSourceService
from vibesensor.web.health_snapshot import build_system_health_snapshot

# Product-risk ceilings: high enough to avoid normal CI scheduler noise, low
# enough to catch stuck ingest, ACK, or publish paths before they become visible.
_MAX_QUEUE_AGE_MS = 500.0
_MAX_ACK_LATENCY_MS = 500.0
_MAX_WS_PUBLISH_MS = 500.0
_LOCATIONS = ("front-left", "front-right", "rear-left", "rear-right", "body")
_STEPS = 18
# The lead sensor skips one frame at step 6 and sends it late at step 10.
_LATE_STEP, _LATE_ARRIVAL_STEP = 6, 10


@dataclass(frozen=True, slots=True)
class _SensorSpec:
    sensor_id: bytes
    location: str
    amplitude: float


@dataclass(frozen=True, slots=True)
class _IngestSmokeContext:
    sensors: list[_SensorSpec]
    ingest_diagnostics: IngestDiagnosticsCollector
    registry: SensorRegistry
    processor: SignalProcessor
    speed_source: SpeedSourceService
    recorder: RunRecorder
    proto: DataDatagramProtocol
    ws_broadcaster: LiveBroadcaster
    websocket: AsyncMock


def _sensor_specs(count: int) -> list[_SensorSpec]:
    amplitudes = (1.0, 0.82, 0.7, 0.58, 0.45)
    return [
        _SensorSpec(
            sensor_id=(i + 1).to_bytes(6, byteorder="big"),
            location=_LOCATIONS[i],
            amplitude=amplitudes[i],
        )
        for i in range(count)
    ]


def _register_sensors(registry: SensorRegistry, sensors: list[_SensorSpec]) -> None:
    for index, sensor in enumerate(sensors, start=1):
        hello = parse_hello(
            pack_hello(
                sensor.sensor_id,
                control_port=9000 + index,
                sample_rate_hz=SAMPLE_RATE_HZ,
                name=f"{sensor.location}-node",
                frame_samples=FRAME_N,
                firmware_version="fw-test",
            ),
        )
        registry.update_from_hello(hello, ("127.0.0.1", 9000 + index))
        complete_clock_sync(registry, sensor.sensor_id.hex())


def _sample_rates(registry: SensorRegistry) -> dict[str, int]:
    active_ids = registry.active_sensor_ids()
    return {
        sensor_id: int(record.sample_rate_hz)
        for sensor_id in active_ids
        if (record := registry.get(sensor_id)) is not None
    }


class _IntakePayloadSource:
    """Minimal live payload exposing ingest progress to the broadcaster."""

    def __init__(self, processor: SignalProcessor) -> None:
        self._processor = processor

    def build_shared_payload(self, *, include_heavy: bool) -> LiveWsPayload:
        total = self._processor.intake_stats()["total_ingested_samples"]
        return cast(LiveWsPayload, {"sensors": [], "total_ingested_samples": total})


def _build_smoke_context(history_db: HistoryDB) -> _IngestSmokeContext:
    sensor_count = 3
    sensors = _sensor_specs(sensor_count)
    ingest_diagnostics = IngestDiagnosticsCollector()
    registry = SensorRegistry()
    processor = build_processor()
    speed_source = observed_speed(GPSSpeedMonitor(gps_enabled=False))
    recorder = build_recorder(
        registry=registry,
        processor=processor,
        speed_source=speed_source,
        history_db=history_db,
        ingest_diagnostics=ingest_diagnostics,
    )
    proto = DataDatagramProtocol(
        registry=registry,
        processor=processor,
        raw_capture_sink=recorder.raw_capture,
        ingest_diagnostics=ingest_diagnostics,
        queue_maxsize=max(24, sensor_count * 6),
    )
    proto.connection_made(DiscardTransport())
    _register_sensors(registry, sensors)
    # One live page, on no sensor of its own.
    ws_broadcaster, (websocket,) = build_broadcaster(
        _IntakePayloadSource(processor),
        None,
        ingest_diagnostics=ingest_diagnostics,
        push_hz=60,
        heavy_push_hz=60,
    )
    return _IngestSmokeContext(
        sensors=sensors,
        ingest_diagnostics=ingest_diagnostics,
        registry=registry,
        processor=processor,
        speed_source=speed_source,
        recorder=recorder,
        proto=proto,
        ws_broadcaster=ws_broadcaster,
        websocket=websocket,
    )


def _backpressure_wait_state(
    ingest_diagnostics: IngestDiagnosticsCollector,
) -> dict[str, object]:
    udp = ingest_diagnostics.udp_snapshot()
    raw_capture = ingest_diagnostics.raw_capture_snapshot()
    ws_publish = ingest_diagnostics.ws_publish_snapshot()
    return {
        "udp_processed_datagrams": udp.processed_datagrams,
        "udp_queue_depth": udp.queue_depth,
        "raw_capture_queue_depth": raw_capture.queue_depth,
        "ws_publish_ticks": ws_publish.total_publish_ticks,
        "ws_active_connections": ws_publish.active_connections,
    }


async def _assert_async_wait_until(
    description: str,
    predicate: Callable[[], object],
    *,
    timeout_s: float = 2.0,
    state: Callable[[], object],
) -> None:
    assert await async_wait_until(predicate, timeout_s=timeout_s), (
        f"Timed out waiting for {description}; state={state()}"
    )


async def _flush_smoke_records(ctx: _IngestSmokeContext) -> None:
    # Production runs compute_all off the event loop (processing_loop.py); doing it
    # inline here would stall the loop and charge that stall to the ingest metrics.
    await asyncio.to_thread(
        ctx.processor.compute_all,
        ctx.registry.active_sensor_ids(),
        sample_rates_hz=_sample_rates(ctx.registry),
    )
    await asyncio.to_thread(ctx.recorder.flush_tick)


async def _drive_bounded_sensor_burst(ctx: _IngestSmokeContext, start_mono: float) -> int:
    seq_by_sensor = {sensor.sensor_id.hex(): 1 for sensor in ctx.sensors}
    deferred_late_seq_by_sensor: dict[str, int] = {}
    expected_processed_datagrams = 0
    for step in range(_STEPS):
        speed_kmh = 35.0 + (step % 9) * 4.0
        ctx.speed_source.apply_settings(manual_speed(speed_kmh))
        for index, sensor in enumerate(ctx.sensors):
            sensor_id = sensor.sensor_id.hex()
            if index == 0 and step == _LATE_STEP:
                deferred_late_seq_by_sensor[sensor_id] = seq_by_sensor[sensor_id]
                seq_by_sensor[sensor_id] += 1
            current_seq = seq_by_sensor[sensor_id]
            ctx.proto.datagram_received(
                # Synced sensor clocks count server-monotonic microseconds.
                wheel_fault_packet(
                    sensor.sensor_id,
                    sensor.amplitude,
                    step=step,
                    seq=current_seq,
                    wheel_hz=wheel_hz(speed_kmh),
                    t0_offset_s=start_mono,
                ),
                ("127.0.0.1", 7000 + index),
            )
            expected_processed_datagrams += 1
            seq_by_sensor[sensor_id] = current_seq + 1
            if (
                index == 0
                and step == _LATE_ARRIVAL_STEP
                and sensor_id in deferred_late_seq_by_sensor
            ):
                ctx.proto.datagram_received(
                    wheel_fault_packet(
                        sensor.sensor_id,
                        sensor.amplitude * 0.95,
                        step=step,
                        seq=deferred_late_seq_by_sensor.pop(sensor_id),
                        wheel_hz=wheel_hz(speed_kmh),
                        t0_offset_s=start_mono,
                    ),
                    ("127.0.0.1", 7000 + index),
                )
                expected_processed_datagrams += 1
        await _periodic_smoke_flush(ctx, step, expected_processed_datagrams)
    return expected_processed_datagrams


async def _periodic_smoke_flush(
    ctx: _IngestSmokeContext,
    step: int,
    expected_processed_datagrams: int,
) -> None:
    if step % 2 == 1:
        await _assert_async_wait_until(
            f"udp processing to reach {expected_processed_datagrams} datagrams",
            lambda expected=expected_processed_datagrams: (
                ctx.ingest_diagnostics.udp_snapshot().processed_datagrams >= expected
            ),
            state=lambda: _backpressure_wait_state(ctx.ingest_diagnostics),
        )
        await _flush_smoke_records(ctx)
    if step % 6 == 5:
        await _assert_async_wait_until(
            "udp queue drain after the current burst",
            lambda: ctx.ingest_diagnostics.udp_snapshot().queue_depth == 0,
            state=lambda: _backpressure_wait_state(ctx.ingest_diagnostics),
        )


async def _finish_smoke_load(ctx: _IngestSmokeContext, expected_processed_datagrams: int) -> None:
    await _assert_async_wait_until(
        "udp queue drain after simulator load completes",
        lambda expected=expected_processed_datagrams: (
            ctx.ingest_diagnostics.udp_snapshot().queue_depth == 0
            and ctx.ingest_diagnostics.udp_snapshot().processed_datagrams >= expected
        ),
        timeout_s=10.0,
        state=lambda: _backpressure_wait_state(ctx.ingest_diagnostics),
    )
    await _flush_smoke_records(ctx)
    await _assert_async_wait_until(
        "raw-capture drain and websocket publish metrics",
        lambda: (
            ctx.ingest_diagnostics.raw_capture_snapshot().queue_depth == 0
            and ctx.ingest_diagnostics.ws_publish_snapshot().total_publish_ticks > 0
        ),
        timeout_s=5.0,
        state=lambda: _backpressure_wait_state(ctx.ingest_diagnostics),
    )


async def _build_smoke_health(ctx: _IngestSmokeContext) -> dict[str, object]:
    return await asyncio.to_thread(
        build_system_health_snapshot,
        ProcessingLoopState(),
        ready_health_state(),
        ctx.processor,
        ctx.registry,
        ctx.recorder,
        ctx.ingest_diagnostics,
        "",
        unknown_power(),
    )


def _assert_smoke_health_contracts(
    health: dict[str, object],
    sensors: list[_SensorSpec],
    expected_processed_datagrams: int,
) -> None:
    ingest = health["ingest"]
    assert isinstance(ingest, dict)
    udp_metrics = ingest["udp"]
    raw_capture_metrics = ingest["raw_capture"]
    ws_metrics = ingest["ws_publish"]
    sensor_metrics = {row["sensor_id"]: row for row in ingest["sensors"]}

    assert udp_metrics["queue_max_depth"] > 0
    assert udp_metrics["dropped_datagrams"] == 0
    assert udp_metrics["processed_datagrams"] == expected_processed_datagrams
    assert 0.0 <= udp_metrics["max_packet_queue_age_ms"] <= _MAX_QUEUE_AGE_MS
    assert 0.0 <= udp_metrics["max_ack_latency_ms"] <= _MAX_ACK_LATENCY_MS
    assert raw_capture_metrics["queue_max_depth"] > 0
    assert raw_capture_metrics["dropped_chunks"] == 0
    assert raw_capture_metrics["write_error_chunks"] == 0
    assert ws_metrics["active_connections"] == 1
    assert ws_metrics["total_publish_ticks"] > 0
    assert 0.0 <= ws_metrics["max_publish_duration_ms"] <= _MAX_WS_PUBLISH_MS
    assert health["intake_stats"]["last_ingest_duration_s"] > 0.0
    assert health["intake_stats"]["last_compute_duration_s"] > 0.0
    assert health["intake_stats"]["last_compute_all_duration_s"] > 0.0
    # The lead sensor's one skipped frame is a drop, then a late packet when it
    # arrives; every sensor's other frames are processed, the late one is not.
    lead_id = sensors[0].sensor_id.hex()
    assert {
        sensor_id: (row["frames_dropped"], row["late_packets"], row["processed_packets"])
        for sensor_id, row in sensor_metrics.items()
    } == {
        sensor.sensor_id.hex(): ((1, 1) if sensor.sensor_id.hex() == lead_id else (0, 0))
        + (_STEPS,)
        for sensor in sensors
    }
    for sensor in sensors:
        row = sensor_metrics[sensor.sensor_id.hex()]
        assert row["processed_samples"] > 0
        assert row["estimated_ingest_hz"] > 0.0


@pytest.mark.asyncio
async def test_ingest_metrics_report_backpressure_contracts_under_bounded_load(
    history_db: HistoryDB,
) -> None:
    ctx = _build_smoke_context(history_db)

    consumer_task = asyncio.create_task(ctx.proto.process_queue())
    ws_task = asyncio.create_task(ctx.ws_broadcaster.run())
    try:
        started = ctx.recorder.start_recording()
        run_id = started.run_id
        assert run_id is not None
        snapshot = ctx.recorder._lifecycle.snapshot()
        assert snapshot is not None
        expected_processed_datagrams = await _drive_bounded_sensor_burst(ctx, snapshot.start_mono_s)
        await _finish_smoke_load(ctx, expected_processed_datagrams)
        _assert_smoke_health_contracts(
            await _build_smoke_health(ctx),
            ctx.sensors,
            expected_processed_datagrams,
        )
        assert sent_json(ctx.websocket)["total_ingested_samples"] > 0
        ctx.websocket.on_drop.assert_not_called()
        await asyncio.to_thread(ctx.recorder.stop_recording)
        assert await asyncio.to_thread(ctx.recorder.post_analysis.wait, timeout_s=30.0)
        stored = await asyncio.to_thread(history_db.get_run, run_id)
        assert stored is not None
        manifest = stored.raw_capture_manifest
        assert manifest is not None
        # Every datagram's frame is captured, the late one too, and counted late.
        assert len(manifest.sensors) == len(ctx.sensors)
        assert manifest.total_samples == expected_processed_datagrams * FRAME_N
        assert manifest.losses.late_packet_chunk_count == 1
    finally:
        consumer_task.cancel()
        ws_task.cancel()
        with suppress(asyncio.CancelledError):
            await consumer_task
        with suppress(asyncio.CancelledError):
            await ws_task
