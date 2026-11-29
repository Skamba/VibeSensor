"""UDP protocol wire constants and binary layouts."""

from __future__ import annotations

import struct

import numpy as np

from vibesensor.ingest import protocol_validator as _protocol_validator

VERSION: int = _protocol_validator.VERSION

MSG_HELLO = 1
MSG_DATA = 2
MSG_CMD = 3
MSG_ACK = 4
MSG_DATA_ACK = 5
MSG_HELLO_ACK = 6

HELLO_CAP_EXPLICIT_ACK = 1 << 0

CMD_IDENTIFY = 1
CMD_SYNC_CLOCK = 2

SENSOR_ID_OFFSET = 2

type WireField = tuple[str, str]
"""One packet field in wire order: ``(name, struct format code)``.

A code of the form ``s:<field>`` marks variable-length bytes whose length is the
value of the named earlier field. These layouts are the one declaration of the
wire format: the ``struct.Struct`` objects below are built from them and
``docs/protocol.md`` renders its field tables from them
(``tools/config/generate_contract_reference_doc.py``).
"""


def is_variable_length(code: str) -> bool:
    """Whether a layout code is variable-length bytes (``s:<length field>``)."""
    return code.startswith("s:")


def _layout_struct(fields: tuple[WireField, ...]) -> struct.Struct:
    return struct.Struct("<" + "".join(code for _name, code in fields))


_PACKET_HEADER_FIELDS: tuple[WireField, ...] = (
    ("msg_type", "B"),
    ("version", "B"),
    ("sensor_id", "6s"),
)
HELLO_BASE_FIELDS: tuple[WireField, ...] = (
    *_PACKET_HEADER_FIELDS,
    ("control_port", "H"),
    ("sample_rate_hz", "H"),
    ("frame_samples", "H"),
    ("name_len", "B"),
)
# What follows the HELLO base; the two strings are UTF-8, at most 32 bytes each.
HELLO_TAIL_FIELDS: tuple[WireField, ...] = (
    ("name", "s:name_len"),
    ("firmware_version_len", "B"),
    ("firmware_version", "s:firmware_version_len"),
    ("queue_overflow_drops", "I"),
    ("capabilities", "B"),
)
DATA_HEADER_FIELDS: tuple[WireField, ...] = (
    *_PACKET_HEADER_FIELDS,
    ("seq", "I"),
    ("t0_us", "Q"),
    ("sample_count", "H"),
)
ACK_FIELDS: tuple[WireField, ...] = (
    *_PACKET_HEADER_FIELDS,
    ("cmd_seq", "I"),
    ("status", "B"),
)
ACK_SYNC_CLOCK_FIELDS: tuple[WireField, ...] = (
    *ACK_FIELDS,
    ("device_receive_us", "Q"),
    ("device_send_us", "Q"),
)
DATA_ACK_FIELDS: tuple[WireField, ...] = (
    *_PACKET_HEADER_FIELDS,
    ("last_seq_received", "I"),
)
HELLO_ACK_FIELDS: tuple[WireField, ...] = _PACKET_HEADER_FIELDS
CMD_HEADER_FIELDS: tuple[WireField, ...] = (
    *_PACKET_HEADER_FIELDS,
    ("cmd_id", "B"),
    ("cmd_seq", "I"),
)
CMD_IDENTIFY_FIELDS: tuple[WireField, ...] = (
    *CMD_HEADER_FIELDS,
    ("duration_ms", "H"),
)
CMD_SYNC_CLOCK_FIELDS: tuple[WireField, ...] = (
    *CMD_HEADER_FIELDS,
    ("server_time_us", "Q"),
    ("applied_offset_us", "q"),
    ("round_trip_us", "I"),
)

HELLO_BASE = _layout_struct(HELLO_BASE_FIELDS)
DATA_HEADER = _layout_struct(DATA_HEADER_FIELDS)
ACK_STRUCT = _layout_struct(ACK_FIELDS)
ACK_SYNC_CLOCK_STRUCT = _layout_struct(ACK_SYNC_CLOCK_FIELDS)
DATA_ACK_STRUCT = _layout_struct(DATA_ACK_FIELDS)
HELLO_ACK_STRUCT = _layout_struct(HELLO_ACK_FIELDS)
CMD_HEADER = _layout_struct(CMD_HEADER_FIELDS)
CMD_IDENTIFY_STRUCT = _layout_struct(CMD_IDENTIFY_FIELDS)
CMD_SYNC_CLOCK_STRUCT = _layout_struct(CMD_SYNC_CLOCK_FIELDS)

# HELLO without its two variable-length strings.
HELLO_FIXED_BYTES = HELLO_BASE.size + sum(
    struct.calcsize("<" + code) for _name, code in HELLO_TAIL_FIELDS if not is_variable_length(code)
)
DATA_HEADER_BYTES: int = DATA_HEADER.size
ACK_BYTES: int = ACK_STRUCT.size
ACK_SYNC_CLOCK_BYTES: int = ACK_SYNC_CLOCK_STRUCT.size
DATA_ACK_BYTES: int = DATA_ACK_STRUCT.size
HELLO_ACK_BYTES: int = HELLO_ACK_STRUCT.size
CMD_HEADER_BYTES: int = CMD_HEADER.size
CMD_IDENTIFY_BYTES: int = CMD_IDENTIFY_STRUCT.size
CMD_SYNC_CLOCK_BYTES: int = CMD_SYNC_CLOCK_STRUCT.size

SAMPLE_DTYPE = np.dtype("<i2")
BYTES_PER_SAMPLE: int = _protocol_validator.ACCEL_AXES * SAMPLE_DTYPE.itemsize
