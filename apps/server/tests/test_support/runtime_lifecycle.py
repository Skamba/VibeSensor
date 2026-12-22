"""Builders for sensor registries and the HELLO/DATA messages they track."""

from __future__ import annotations

import numpy as np

from vibesensor.ingest.protocol_messages import DataMessage, HelloMessage
from vibesensor.ingest.registry import SensorRegistry


def build_registry(
    *,
    live_ttl_seconds: float = 10.0,
    retention_ttl_seconds: float = 120.0,
) -> SensorRegistry:
    return SensorRegistry(
        live_ttl_seconds=live_ttl_seconds,
        retention_ttl_seconds=retention_ttl_seconds,
    )


def make_hello_message(
    sensor_id_hex: str = "aabbccddeeff",
    *,
    control_port: int = 9010,
    sample_rate_hz: int = 800,
    name: str = "node-1",
    firmware_version: str = "fw",
    frame_samples: int = 0,
    queue_overflow_drops: int = 0,
) -> HelloMessage:
    return HelloMessage(
        sensor_id=bytes.fromhex(sensor_id_hex),
        control_port=control_port,
        sample_rate_hz=sample_rate_hz,
        name=name,
        firmware_version=firmware_version,
        frame_samples=frame_samples,
        queue_overflow_drops=queue_overflow_drops,
    )


def make_data_message(
    sensor_id: bytes,
    seq: int,
    t0_us: int,
    *,
    sample_count: int = 100,
    samples: np.ndarray | None = None,
) -> DataMessage:
    return DataMessage(
        sensor_id=sensor_id,
        seq=seq,
        t0_us=t0_us,
        sample_count=sample_count,
        samples=samples if samples is not None else np.zeros((sample_count, 3), dtype=np.int16),
    )


def build_registry_with_hello(
    sensor_id_hex: str = "aabbccddeeff",
) -> tuple[SensorRegistry, bytes]:
    registry = build_registry()
    hello = make_hello_message(sensor_id_hex)
    registry.update_from_hello(hello, ("10.4.0.2", hello.control_port))
    return registry, hello.sensor_id
