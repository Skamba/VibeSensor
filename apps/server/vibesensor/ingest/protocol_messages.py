"""UDP protocol message DTOs and sensor-id helpers."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from vibesensor.ingest.protocol_wire import SENSOR_ID_BYTES, SENSOR_ID_OFFSET


@dataclass(slots=True)
class HelloMessage:
    """Decoded HELLO message sent by an ESP32 sensor on connect."""

    sensor_id: bytes
    control_port: int
    sample_rate_hz: int
    name: str
    firmware_version: str
    frame_samples: int = 0
    queue_overflow_drops: int = 0
    capabilities: int = 0


@dataclass(slots=True)
class DataMessage:
    """Decoded DATA message containing one frame of accelerometer samples."""

    sensor_id: bytes
    seq: int
    t0_us: int
    sample_count: int
    samples: np.ndarray


@dataclass(slots=True)
class CmdMessage:
    """Decoded CMD message: a command sent from server to a sensor node."""

    sensor_id: bytes
    cmd_id: int
    cmd_seq: int
    params: bytes


@dataclass(slots=True)
class AckMessage:
    """Decoded ACK message: a command acknowledgment sent by a sensor node."""

    sensor_id: bytes
    cmd_seq: int
    status: int
    device_receive_us: int | None = None
    device_send_us: int | None = None


@dataclass(slots=True)
class HelloAckMessage:
    """Decoded HELLO_ACK message: server acknowledgment of HELLO receipt."""

    sensor_id: bytes


def extract_sensor_id_hex(data: bytes) -> str | None:
    """Extract sensor_id as hex string from a raw protocol message, or None."""
    end = SENSOR_ID_OFFSET + SENSOR_ID_BYTES
    if len(data) < end:
        return None
    return data[SENSOR_ID_OFFSET:end].hex()


def validate_sensor_id(sensor_id: bytes) -> None:
    """Raise if *sensor_id* is not exactly 6 bytes."""
    if len(sensor_id) != SENSOR_ID_BYTES:
        raise ValueError(f"sensor_id must be {SENSOR_ID_BYTES} bytes, got {len(sensor_id)}")


def sensor_id_mac(sensor_id: bytes | str) -> str:
    """Return *sensor_id* formatted as a colon-separated MAC address string."""
    raw = parse_sensor_id(sensor_id) if isinstance(sensor_id, str) else sensor_id
    validate_sensor_id(raw)
    return ":".join(f"{b:02x}" for b in raw)


def parse_sensor_id(sensor_id_text: str) -> bytes:
    """Parse a hex or colon-separated MAC string into 6 bytes."""
    compact = sensor_id_text.replace(":", "").strip().lower()
    if len(compact) != 12:
        raise ValueError("sensor_id must be 12 hex chars")
    return bytes.fromhex(compact)
