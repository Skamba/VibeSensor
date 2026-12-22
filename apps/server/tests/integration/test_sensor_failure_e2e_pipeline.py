"""Exercise end-to-end sensor failure handling across ingest, analysis, and PDF prep."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from types import SimpleNamespace

import anyio
from test_support.core import wheel_hz
from test_support.ingest_pipeline import (
    FRAME_N,
    SAMPLE_RATE_HZ,
    build_processor,
    build_recorder,
    ready_health_state,
    wheel_fault_packet,
)
from test_support.pdf import extract_pdf_text
from test_support.power import unknown_power
from test_support.speed import manual_speed, observed_speed
from test_support.udp_transports import DiscardTransport

from vibesensor.dsp.constants import FFT_UPDATE_HZ
from vibesensor.history.history_db import HistoryDB
from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
from vibesensor.ingest.protocol_packing import pack_hello
from vibesensor.ingest.protocol_parsing import parse_hello
from vibesensor.ingest.registry import STREAM_START_GRACE_S, SensorRegistry
from vibesensor.ingest.udp_data_rx import DataDatagramProtocol
from vibesensor.live.processing_loop import ProcessingLoop, ProcessingLoopState
from vibesensor.report.pdf import render_report_pdf
from vibesensor.report.view_model import QualityCheck, ReportView, build_report_view
from vibesensor.settings.sensor_config import SensorConfig
from vibesensor.speed.gps_speed import GPSSpeedMonitor
from vibesensor.web.health_snapshot import build_system_health_snapshot

_STEPS = 70


@dataclass(frozen=True, slots=True)
class _SensorConfig:
    sensor_id: bytes
    location: str
    amplitude: float
    queue_overflow_drops: int = 0


@dataclass(frozen=True, slots=True)
class _PipelineArtifacts:
    analysis: dict[str, object]
    health: dict[str, object]
    pdf_bytes: bytes
    pdf_text: str
    report_view: ReportView


type _BeforeStepHook = Callable[[int, SensorRegistry, dict[str, int]], None]


SENSORS: tuple[_SensorConfig, ...] = (
    _SensorConfig(bytes.fromhex("020000000001"), "front-left", 1.00),
    _SensorConfig(bytes.fromhex("020000000002"), "front-right", 0.58),
    _SensorConfig(bytes.fromhex("020000000003"), "rear-left", 0.50),
    _SensorConfig(bytes.fromhex("020000000004"), "rear-right", 0.42),
)


def _register_sensor(
    registry: SensorRegistry,
    sensor: _SensorConfig,
    *,
    now_mono: float | None = None,
) -> None:
    hello = parse_hello(
        pack_hello(
            sensor.sensor_id,
            control_port=9001,
            sample_rate_hz=SAMPLE_RATE_HZ,
            name=f"{sensor.location}-node",
            frame_samples=FRAME_N,
            firmware_version="fw-test",
            queue_overflow_drops=sensor.queue_overflow_drops,
        ),
    )
    registry.update_from_hello(hello, ("127.0.0.1", 9001), now_mono=now_mono)


def _stream_start_mono(registry: SensorRegistry, sensor: _SensorConfig) -> float:
    record = registry.get(sensor.sensor_id.hex())
    assert record is not None and record.stream_start_mono is not None
    return record.stream_start_mono


def _run_tick(loop: ProcessingLoop) -> int:
    return anyio.run(lambda: loop.run_tick(sync_clock=False))


def _run_suitability_state(analysis: dict[str, object], check_key: str) -> str | None:
    for raw_check in analysis.get("run_suitability") or []:
        if isinstance(raw_check, dict) and raw_check.get("check_key") == check_key:
            state = raw_check.get("state")
            return str(state) if isinstance(state, str) else None
    return None


def _quality_check(report_view: ReportView, label: str) -> QualityCheck:
    for check in report_view.quality.checks:
        if check.label == label:
            return check
    raise AssertionError(f"Missing data-quality check {label!r}")


def _run_pipeline(
    history_db: HistoryDB,
    *,
    sensors: tuple[_SensorConfig, ...] = SENSORS,
    before_step: _BeforeStepHook | None = None,
) -> _PipelineArtifacts:
    registry = SensorRegistry()
    processor = build_processor()
    speed_source = observed_speed(GPSSpeedMonitor(gps_enabled=False))
    logger = build_recorder(
        registry=registry,
        processor=processor,
        speed_source=speed_source,
        history_db=history_db,
        # Recording needs placed sensors: each sensor's location code.
        sensor_metadata_reader=SimpleNamespace(
            get_sensors=lambda: {
                sensor.sensor_id.hex(): SensorConfig(
                    location_code=f"{sensor.location}_wheel".replace("-", "_")
                )
                for sensor in sensors
            }
        ),
    )
    proto = DataDatagramProtocol(registry=registry, processor=processor, queue_maxsize=256)
    proto.connection_made(DiscardTransport())
    loop_state = ProcessingLoopState()
    loop = ProcessingLoop(
        state=loop_state,
        fft_update_hz=FFT_UPDATE_HZ,
        sample_rate_hz=SAMPLE_RATE_HZ,
        fft_n=FRAME_N,
        registry=registry,
        processor=processor,
    )

    for sensor in sensors:
        _register_sensor(registry, sensor)

    run_id = logger.start_recording().run_id
    assert run_id is not None
    seq_by_sensor = {sensor.sensor_id.hex(): 1 for sensor in sensors}

    for step in range(_STEPS):
        if before_step is not None:
            before_step(step, registry, seq_by_sensor)
        if step < 35:
            speed_kmh = 20.0 + (80.0 * step / 34.0)
        else:
            speed_kmh = 100.0 - (60.0 * (step - 35) / 34.0)
        speed_source.apply_settings(manual_speed(speed_kmh))

        for sensor in sensors:
            sensor_id = sensor.sensor_id.hex()
            packet = wheel_fault_packet(
                sensor.sensor_id,
                sensor.amplitude,
                step=step,
                seq=seq_by_sensor[sensor_id],
                wheel_hz=wheel_hz(speed_kmh),
            )
            proto._process_datagram(packet, ("127.0.0.1", 5005), received_mono_s=time.monotonic())
            seq_by_sensor[sensor_id] += 1

        _run_tick(loop)
        logger.flush_tick()

    logger.stop_recording()
    assert logger.post_analysis.wait(timeout_s=20.0)

    run = history_db.get_run(run_id)
    assert run is not None
    assert run.status.value == "complete"
    analysis = run.analysis
    assert analysis is not None

    report_view = build_report_view(analysis.payload, run.metadata)
    pdf_bytes = render_report_pdf(report_view)
    health = build_system_health_snapshot(
        loop_state,
        ready_health_state(),
        processor,
        registry,
        logger,
        IngestDiagnosticsCollector(),
        "",
        unknown_power(),
    )
    return _PipelineArtifacts(
        analysis=analysis,
        health=health,
        pdf_bytes=pdf_bytes,
        pdf_text=extract_pdf_text(pdf_bytes).lower(),
        report_view=report_view,
    )


def test_sensor_queue_overflow_counter_reaches_report_data_trust(
    history_db: HistoryDB,
) -> None:
    overflow_sensor = next(sensor for sensor in SENSORS if sensor.location == "front-right")

    def _before_step(step: int, registry: SensorRegistry, _seq_by_sensor: dict[str, int]) -> None:
        # Mid-run HELLOs, after the stream's startup grace.
        mid_run_mono = time.monotonic() + STREAM_START_GRACE_S
        if step == 24:
            _register_sensor(
                registry, replace(overflow_sensor, queue_overflow_drops=3), now_mono=mid_run_mono
            )
        if step == 48:
            _register_sensor(
                registry, replace(overflow_sensor, queue_overflow_drops=7), now_mono=mid_run_mono
            )

    artifacts = _run_pipeline(history_db, before_step=_before_step)

    assert artifacts.health["status"] == "warn"
    assert artifacts.health["data_loss"]["queue_overflow_drops"] == 7
    assert "queue_overflow_drops" in artifacts.health["degradation_reasons"]
    assert (
        _run_suitability_state(
            artifacts.analysis,
            "SUITABILITY_CHECK_FRAME_INTEGRITY",
        )
        == "warn"
    )
    frame_integrity = _quality_check(artifacts.report_view, "Frame integrity")
    assert not frame_integrity.passed
    assert "0 dropped frames" in frame_integrity.detail
    assert "7 queue overflows" in frame_integrity.detail
    # The PDF wraps its lines anywhere: compare its words.
    assert "7 queue overflows detected" in " ".join(artifacts.pdf_text.split())


def test_overflow_from_before_a_server_restart_is_no_warning_and_no_run_loss(
    history_db: HistoryDB,
) -> None:
    """A sensor streams on through a server update; its queue overflowed meanwhile."""
    overflow_sensor = next(sensor for sensor in SENSORS if sensor.location == "front-right")
    sensors = tuple(
        replace(sensor, queue_overflow_drops=31) if sensor is overflow_sensor else sensor
        for sensor in SENSORS
    )

    def _before_step(step: int, registry: SensorRegistry, _seq_by_sensor: dict[str, int]) -> None:
        if step == 2:
            # Its next HELLO, a second into its stream: one more drop while its
            # backlog drained.
            _register_sensor(
                registry,
                replace(overflow_sensor, queue_overflow_drops=32),
                now_mono=_stream_start_mono(registry, overflow_sensor) + 1.0,
            )

    artifacts = _run_pipeline(history_db, sensors=sensors, before_step=_before_step)

    assert artifacts.health["status"] == "ok"
    assert artifacts.health["recent_data_loss"]["queue_overflow_drops"] == 0
    assert artifacts.health["data_loss"]["queue_overflow_drops"] == 32
    assert _run_suitability_state(artifacts.analysis, "SUITABILITY_CHECK_FRAME_INTEGRITY") == "pass"
    assert _quality_check(artifacts.report_view, "Frame integrity").passed
