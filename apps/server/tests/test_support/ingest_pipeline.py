"""The live ingest chain the integration tests drive: processor, recorder and DATA frames."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import numpy as np

from test_support.speed import observed_speed
from vibesensor.health.state import RuntimeHealthState
from vibesensor.history.history_db import HistoryDB
from vibesensor.ingest.protocol_packing import pack_data
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.live.processor import SignalProcessor
from vibesensor.recording.recorder import RunRecorder, RunRecorderConfig
from vibesensor.speed.gps_speed import GPSSpeedMonitor

FRAME_N = 256
SAMPLE_RATE_HZ = 800
ACCEL_SCALE_G_PER_LSB = 0.0005


def build_processor() -> SignalProcessor:
    return SignalProcessor(
        sample_rate_hz=SAMPLE_RATE_HZ,
        waveform_seconds=4,
        waveform_display_hz=100,
        fft_n=FRAME_N,
        spectrum_max_hz=200,
        accel_scale_g_per_lsb=ACCEL_SCALE_G_PER_LSB,
    )


def build_recorder(
    *,
    registry: SensorRegistry,
    processor: SignalProcessor,
    gps_monitor: GPSSpeedMonitor,
    history_db: HistoryDB,
    **collaborators: Any,
) -> RunRecorder:
    """A recorder that persists to *history_db*, as the Pi's is wired (English, no time zone)."""
    collaborators.setdefault("ui_preferences", SimpleNamespace(language="en", time_zone=None))
    return RunRecorder(
        RunRecorderConfig(
            metrics_log_hz=20,
            sensor_model="ADXL345",
            default_sample_rate_hz=SAMPLE_RATE_HZ,
            fft_window_size_samples=FRAME_N,
            persist_history_db=True,
        ),
        registry=registry,
        gps_monitor=observed_speed(gps_monitor),
        processor=processor,
        history_db=history_db,
        **collaborators,
    )


def wheel_fault_packet(
    sensor_id: bytes,
    amplitude: float,
    *,
    step: int,
    seq: int,
    wheel_hz: float,
    t0_offset_s: float = 0.0,
) -> bytes:
    """Frame *step* of a sensor shaking at the wheel order and its second harmonic.

    The x axis carries *amplitude* (g) at the two orders over seeded noise; the
    frame starts *t0_offset_s* after the sensor clock's zero.
    """
    t = (np.arange(FRAME_N) + step * FRAME_N) / SAMPLE_RATE_HZ
    rng = np.random.default_rng(seed=(step << 8) + int.from_bytes(sensor_id, "big"))
    signal = (
        amplitude * 0.45 * np.sin(2 * math.pi * wheel_hz * t)
        + amplitude * 0.20 * np.sin(2 * math.pi * (2.0 * wheel_hz) * t + 0.4)
        + 0.04 * rng.normal(size=FRAME_N)
    )
    raw_x = np.clip(np.round(signal / ACCEL_SCALE_G_PER_LSB), -32768, 32767).astype(np.int16)
    samples_i16 = np.stack([raw_x, np.zeros_like(raw_x), np.zeros_like(raw_x)], axis=1)
    return pack_data(
        sensor_id,
        seq=seq,
        t0_us=int((t0_offset_s + step * FRAME_N / SAMPLE_RATE_HZ) * 1_000_000),
        samples=samples_i16,
    )


def ready_health_state() -> RuntimeHealthState:
    health_state = RuntimeHealthState()
    health_state.mark_ready()
    return health_state
