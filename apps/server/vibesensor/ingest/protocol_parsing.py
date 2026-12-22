"""UDP protocol byte decoders."""

from __future__ import annotations

import logging
import struct
from typing import Any

import numpy as np

from vibesensor.common.exceptions import ProtocolError
from vibesensor.ingest.protocol_messages import (
    AckMessage,
    CmdMessage,
    DataMessage,
    HelloAckMessage,
    HelloMessage,
)
from vibesensor.ingest.protocol_wire import (
    ACCEL_AXES,
    ACK_BYTES,
    ACK_STRUCT,
    ACK_SYNC_CLOCK_BYTES,
    BYTES_PER_SAMPLE,
    CMD_HEADER,
    CMD_HEADER_BYTES,
    CMD_IDENTIFY,
    CMD_SYNC_CLOCK,
    DATA_HEADER,
    DATA_HEADER_BYTES,
    HELLO_ACK_BYTES,
    HELLO_ACK_STRUCT,
    HELLO_BASE,
    HELLO_MAX_NAME_BYTES,
    MAX_SAMPLE_COUNT,
    MSG_ACK,
    MSG_CMD,
    MSG_DATA,
    MSG_HELLO,
    MSG_HELLO_ACK,
    SAMPLE_DTYPE,
    VERSION,
)

LOGGER = logging.getLogger("vibesensor.ingest.protocol")


class ProtocolVersionMismatch(ProtocolError):
    """Protocol error raised when a packet uses an unsupported wire version."""

    def __init__(self, *, label: str, expected_version: int, actual_version: int) -> None:
        super().__init__(
            f"{label} version mismatch: expected {expected_version}, got {actual_version}",
        )
        self.expected_version = expected_version
        self.actual_version = actual_version


def _unpack_header(
    label: str, layout: struct.Struct, data: bytes, msg_type: int
) -> tuple[Any, ...]:
    """Return the fields after the message type and version, having checked those."""
    if len(data) < layout.size:
        raise ProtocolError(f"{label} too short")
    actual_type, version, *fields = layout.unpack_from(data)
    if actual_type != msg_type:
        raise ProtocolError(f"Invalid {label} header")
    if version != VERSION:
        raise ProtocolVersionMismatch(label=label, expected_version=VERSION, actual_version=version)
    return tuple(fields)


def _hello_text(field: str, raw: bytes) -> str:
    if len(raw) > HELLO_MAX_NAME_BYTES:
        LOGGER.warning(
            "HELLO %s field is %d bytes (max expected %d); accepting but truncating stored value",
            field,
            len(raw),
            HELLO_MAX_NAME_BYTES,
        )
    return raw[:HELLO_MAX_NAME_BYTES].decode("utf-8", errors="replace")


def parse_hello(data: bytes) -> HelloMessage:
    """Decode a raw HELLO message into a :class:`HelloMessage`."""
    sensor_id, control_port, sample_rate_hz, frame_samples, name_len = _unpack_header(
        "HELLO", HELLO_BASE, data, MSG_HELLO
    )
    if sample_rate_hz == 0:
        raise ProtocolError("HELLO sample_rate_hz must not be zero")
    if control_port == 0:
        LOGGER.warning("HELLO control_port is 0; sensor may not be reachable for commands")

    name_end = HELLO_BASE.size + name_len
    if len(data) < name_end:
        raise ProtocolError("HELLO missing name bytes")
    if len(data) < name_end + 1:
        raise ProtocolError("HELLO missing firmware length")
    firmware_end = name_end + 1 + data[name_end]
    if len(data) < firmware_end:
        raise ProtocolError("HELLO firmware length out of range")
    if len(data) < firmware_end + 4:
        raise ProtocolError("HELLO missing queue_overflow_drops")
    if len(data) < firmware_end + 5:
        raise ProtocolError("HELLO missing capabilities")
    queue_overflow_drops, capabilities = struct.unpack_from("<IB", data, firmware_end)

    return HelloMessage(
        sensor_id=sensor_id,
        control_port=control_port,
        sample_rate_hz=sample_rate_hz,
        frame_samples=frame_samples,
        name=_hello_text("name", data[HELLO_BASE.size : name_end]),
        firmware_version=_hello_text("firmware_version", data[name_end + 1 : firmware_end]),
        queue_overflow_drops=queue_overflow_drops,
        capabilities=capabilities,
    )


def parse_data(data: bytes) -> DataMessage:
    """Decode a raw DATA message into a :class:`DataMessage`."""
    sensor_id, seq, t0_us, sample_count = _unpack_header("DATA", DATA_HEADER, data, MSG_DATA)
    if sample_count > MAX_SAMPLE_COUNT:
        raise ProtocolError(f"DATA sample_count {sample_count} exceeds maximum {MAX_SAMPLE_COUNT}")
    if sample_count == 0:
        raise ProtocolError("DATA sample_count must not be zero")
    expected_len = DATA_HEADER_BYTES + sample_count * BYTES_PER_SAMPLE
    if len(data) != expected_len:
        raise ProtocolError(f"DATA payload size mismatch: expected {expected_len}, got {len(data)}")

    samples = np.frombuffer(
        data,
        dtype=SAMPLE_DTYPE,
        count=sample_count * ACCEL_AXES,
        offset=DATA_HEADER_BYTES,
    ).reshape(sample_count, ACCEL_AXES)
    samples.setflags(write=False)
    return DataMessage(
        sensor_id=sensor_id,
        seq=seq,
        t0_us=t0_us,
        sample_count=sample_count,
        samples=samples,
    )


def parse_cmd(data: bytes) -> CmdMessage:
    """Decode a raw CMD message into a :class:`CmdMessage`."""
    sensor_id, cmd_id, cmd_seq = _unpack_header("CMD", CMD_HEADER, data, MSG_CMD)
    if cmd_id not in (CMD_IDENTIFY, CMD_SYNC_CLOCK):
        raise ProtocolError(f"CMD has unsupported cmd_id={cmd_id}")
    return CmdMessage(
        sensor_id=sensor_id, cmd_id=cmd_id, cmd_seq=cmd_seq, params=data[CMD_HEADER_BYTES:]
    )


def parse_hello_ack(data: bytes) -> HelloAckMessage:
    """Decode a raw HELLO_ACK message into a :class:`HelloAckMessage`."""
    if len(data) != HELLO_ACK_BYTES:
        raise ProtocolError("HELLO_ACK has unexpected size")
    (sensor_id,) = _unpack_header("HELLO_ACK", HELLO_ACK_STRUCT, data, MSG_HELLO_ACK)
    return HelloAckMessage(sensor_id=sensor_id)


def parse_ack(data: bytes) -> AckMessage:
    """Decode a raw ACK message into an :class:`AckMessage`."""
    if len(data) > ACK_BYTES and len(data) != ACK_SYNC_CLOCK_BYTES:
        raise ProtocolError(
            "ACK has unexpected size "
            f"{len(data)} bytes (expected {ACK_BYTES} or {ACK_SYNC_CLOCK_BYTES})"
        )
    sensor_id, cmd_seq, status = _unpack_header("ACK", ACK_STRUCT, data, MSG_ACK)
    ack = AckMessage(sensor_id=sensor_id, cmd_seq=cmd_seq, status=status)
    if len(data) == ACK_SYNC_CLOCK_BYTES:
        ack.device_receive_us, ack.device_send_us = struct.unpack_from("<QQ", data, ACK_BYTES)
    return ack
