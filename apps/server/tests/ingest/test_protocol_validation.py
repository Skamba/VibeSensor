"""UDP protocol parser and packer validation edges."""

from __future__ import annotations

import logging
import struct
from collections.abc import Callable

import numpy as np
import pytest

from vibesensor.common.exceptions import ProtocolError
from vibesensor.ingest.protocol_packing import (
    pack_ack,
    pack_cmd_identify,
    pack_cmd_sync_clock,
    pack_data,
    pack_hello,
)
from vibesensor.ingest.protocol_parsing import (
    parse_ack,
    parse_cmd,
    parse_data,
    parse_hello,
    parse_hello_ack,
)
from vibesensor.ingest.protocol_validator import MAX_SAMPLE_COUNT
from vibesensor.ingest.protocol_wire import (
    ACK_STRUCT,
    CMD_HEADER_BYTES,
    DATA_HEADER_BYTES,
    HELLO_ACK_STRUCT,
    HELLO_BASE,
    HELLO_CAP_EXPLICIT_ACK,
    HELLO_FIXED_BYTES,
    MSG_HELLO,
)


def test_parse_hello_rejects_missing_capabilities() -> None:
    sensor_id = bytes.fromhex("a1b2c3d4e5f6")
    legacy_packet = pack_hello(
        sensor_id=sensor_id,
        control_port=9123,
        sample_rate_hz=800,
        name="front-left",
        frame_samples=200,
        firmware_version="fw-test",
        queue_overflow_drops=7,
        capabilities=HELLO_CAP_EXPLICIT_ACK,
    )[:-1]

    with pytest.raises(ProtocolError, match="HELLO missing capabilities"):
        parse_hello(legacy_packet)


@pytest.mark.parametrize(
    ("parse_fn", "short_data", "match"),
    [
        (parse_hello, b"\x01", "HELLO too short"),
        (parse_data, b"\x02\x01", "DATA too short"),
        (parse_cmd, b"\x03\x01", "CMD too short"),
    ],
    ids=["hello", "data", "cmd"],
)
def test_parse_too_short(parse_fn, short_data: bytes, match: str) -> None:
    with pytest.raises(ProtocolError, match=match):
        parse_fn(short_data)


@pytest.mark.parametrize(
    ("parse_fn", "data", "match"),
    [
        (
            parse_hello,
            b"\xff\x01" + b"\x00" * (HELLO_FIXED_BYTES - 2),
            "Invalid HELLO header",
        ),
        (
            parse_data,
            b"\xff\x01" + b"\x00" * (DATA_HEADER_BYTES - 2),
            "Invalid DATA header",
        ),
        (
            parse_cmd,
            b"\xff\x01" + b"\x00" * (CMD_HEADER_BYTES - 2),
            "Invalid CMD header",
        ),
        (
            parse_ack,
            ACK_STRUCT.pack(0xFF, 0x01, b"\x00" * 6, 0, 0),
            "Invalid ACK header",
        ),
        (
            parse_hello_ack,
            HELLO_ACK_STRUCT.pack(0xFF, 0x01, b"\x00" * 6),
            "Invalid HELLO_ACK header",
        ),
    ],
    ids=["hello", "data", "cmd", "ack", "hello_ack"],
)
def test_parse_rejects_invalid_headers(
    parse_fn: Callable[[bytes], object],
    data: bytes,
    match: str,
) -> None:
    with pytest.raises(ProtocolError, match=match):
        parse_fn(data)


def test_parse_hello_missing_name() -> None:
    sensor_id = bytes.fromhex("aabbccddeeff")
    header = pack_hello(sensor_id, 9000, 800, "test")
    truncated = header[: HELLO_BASE.size]
    truncated = truncated[:-1] + b"\xff"

    with pytest.raises(ProtocolError, match="HELLO missing name"):
        parse_hello(truncated)


def test_parse_hello_firmware_length_out_of_range() -> None:
    sensor_id = bytes.fromhex("aabbccddeeff")
    pkt = bytearray(pack_hello(sensor_id, 9000, 800, "test", firmware_version=""))

    fw_len_offset = HELLO_BASE.size + len("test")
    pkt[fw_len_offset] = 10
    truncated_fw = bytes(pkt[: fw_len_offset + 2])
    with pytest.raises(ProtocolError, match="firmware length out of range"):
        parse_hello(truncated_fw)


def test_parse_data_payload_size_mismatch() -> None:
    sensor_id = bytes.fromhex("010203040506")
    samples = np.zeros((1, 3), dtype="<i2")
    pkt = pack_data(sensor_id, seq=1, t0_us=0, samples=samples)

    with pytest.raises(ProtocolError, match="payload size mismatch"):
        parse_data(pkt[:-1])


@pytest.mark.parametrize(
    "bad_samples",
    [np.array([1, 2, 3], dtype=np.int16), np.zeros((10, 2), dtype=np.int16)],
    ids=["one-dimensional", "two-axes"],
)
def test_pack_data_rejects_wrong_shape(bad_samples: np.ndarray) -> None:
    sensor_id = bytes.fromhex("010203040506")

    with pytest.raises(ValueError, match="shaped.*N.*3"):
        pack_data(sensor_id, seq=1, t0_us=0, samples=bad_samples)


@pytest.mark.parametrize(
    ("sample_count", "match"),
    [
        (0, "DATA sample_count must not be zero"),
        (MAX_SAMPLE_COUNT + 1, f"exceeds maximum {MAX_SAMPLE_COUNT}"),
    ],
    ids=["zero", "over-maximum"],
)
def test_parse_data_rejects_out_of_range_sample_count(sample_count: int, match: str) -> None:
    packet = bytearray(
        pack_data(
            bytes.fromhex("010203040506"),
            seq=1,
            t0_us=0,
            samples=np.zeros((1, 3), dtype="<i2"),
        )
    )
    struct.pack_into("<H", packet, DATA_HEADER_BYTES - 2, sample_count)

    with pytest.raises(ProtocolError, match=match):
        parse_data(bytes(packet))


@pytest.mark.parametrize(
    ("parse_fn", "short_data", "match"),
    [
        (parse_ack, b"\x04\x01\x00", "ACK too short"),
        (parse_hello_ack, b"\x06\x01\x00", "HELLO_ACK has unexpected size"),
    ],
    ids=["ack", "hello_ack"],
)
def test_parse_wrong_size(parse_fn, short_data: bytes, match: str) -> None:
    with pytest.raises(ProtocolError, match=match):
        parse_fn(short_data)


def test_parse_ack_rejects_unknown_extended_size() -> None:
    pkt = pack_ack(bytes.fromhex("aabbccddeeff"), cmd_seq=7, status=0) + b"\x00"

    with pytest.raises(ProtocolError, match="ACK has unexpected size"):
        parse_ack(pkt)


def test_parse_hello_rejects_zero_sample_rate() -> None:
    sensor_id = bytes.fromhex("aabbccddeeff")
    name_bytes = b"sensor"
    raw = HELLO_BASE.pack(MSG_HELLO, 1, sensor_id, 9000, 0, 200, len(name_bytes))
    raw += name_bytes + bytes([0]) + struct.pack("<I", 0) + bytes([HELLO_CAP_EXPLICIT_ACK])

    with pytest.raises(ProtocolError, match="sample_rate_hz must not be zero"):
        parse_hello(raw)


def test_parse_hello_warns_on_zero_control_port(caplog: pytest.LogCaptureFixture) -> None:
    sensor_id = bytes.fromhex("aabbccddeeff")
    name_bytes = b"sensor"
    raw = HELLO_BASE.pack(MSG_HELLO, 1, sensor_id, 0, 800, 200, len(name_bytes))
    raw += name_bytes + bytes([0]) + struct.pack("<I", 0) + bytes([HELLO_CAP_EXPLICIT_ACK])

    with caplog.at_level(logging.WARNING, logger="vibesensor.ingest.protocol"):
        msg = parse_hello(raw)

    assert msg.control_port == 0
    assert any("control_port is 0" in r.message for r in caplog.records)


def test_pack_hello_rejects_wrong_sensor_id_length() -> None:
    with pytest.raises(ValueError, match="sensor_id must be 6 bytes"):
        pack_hello(b"\x01\x02\x03", 9000, 800, "test")


def test_pack_data_rejects_empty_samples() -> None:
    sensor_id = bytes.fromhex("aabbccddeeff")
    with pytest.raises(ValueError, match="must not be empty"):
        pack_data(sensor_id, seq=1, t0_us=0, samples=np.zeros((0, 3), dtype="<i2"))


def test_parse_cmd_rejects_unknown_cmd_id() -> None:
    sensor_id = bytes.fromhex("aabbccddeeff")
    raw = struct.pack("<BB6sBI", 3, 1, sensor_id, 99, 42)

    with pytest.raises(ProtocolError, match="unsupported cmd_id=99"):
        parse_cmd(raw)


@pytest.mark.parametrize(
    "pack",
    [
        lambda sensor_id: pack_cmd_identify(sensor_id, cmd_seq=-1, duration_ms=500),
        lambda sensor_id: pack_cmd_sync_clock(sensor_id, cmd_seq=-5, server_time_us=1_000_000),
        lambda sensor_id: pack_ack(sensor_id, cmd_seq=-1),
    ],
    ids=["cmd-identify", "cmd-sync-clock", "ack"],
)
def test_pack_rejects_negative_cmd_seq(pack: Callable[[bytes], bytes]) -> None:
    with pytest.raises(ValueError, match="cmd_seq must be non-negative"):
        pack(bytes.fromhex("aabbccddeeff"))
