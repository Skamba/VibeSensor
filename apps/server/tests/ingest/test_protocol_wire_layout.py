"""The declared field layouts must keep producing the deployed wire format.

Sensors in the field speak this format; a layout edit that changes a packet's
bytes has to be a deliberate protocol change, so the formats are pinned here.
"""

from __future__ import annotations

import pytest

from vibesensor.ingest import protocol_wire


@pytest.mark.parametrize(
    ("struct_name", "wire_format"),
    [
        ("HELLO_BASE", "<BB6sHHHB"),
        ("DATA_HEADER", "<BB6sIQH"),
        ("ACK_STRUCT", "<BB6sIB"),
        ("ACK_SYNC_CLOCK_STRUCT", "<BB6sIBQQ"),
        ("DATA_ACK_STRUCT", "<BB6sI"),
        ("HELLO_ACK_STRUCT", "<BB6s"),
        ("CMD_HEADER", "<BB6sBI"),
        ("CMD_IDENTIFY_STRUCT", "<BB6sBIH"),
        ("CMD_SYNC_CLOCK_STRUCT", "<BB6sBIQqI"),
    ],
)
def test_layout_builds_the_deployed_wire_format(struct_name: str, wire_format: str) -> None:
    assert getattr(protocol_wire, struct_name).format == wire_format


def test_hello_fixed_bytes_counts_every_fixed_size_field() -> None:
    # 15-byte base, then firmware_version_len (1), queue_overflow_drops (4), capabilities (1).
    assert protocol_wire.HELLO_FIXED_BYTES == 21
    assert [name for name, code in protocol_wire.HELLO_TAIL_FIELDS if code.startswith("s:")] == [
        "name",
        "firmware_version",
    ]


def test_every_packet_starts_with_type_version_and_client_id() -> None:
    layouts = [
        value
        for name, value in vars(protocol_wire).items()
        if name.endswith("_FIELDS") and name not in {"_PACKET_HEADER_FIELDS", "HELLO_TAIL_FIELDS"}
    ]
    assert len(layouts) == 9
    for layout in layouts:
        assert layout[:3] == (("msg_type", "B"), ("version", "B"), ("client_id", "6s"))
    assert protocol_wire.CLIENT_ID_OFFSET == 2
