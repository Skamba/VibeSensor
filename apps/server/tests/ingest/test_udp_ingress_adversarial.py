"""Focused adversarial coverage for UDP ingress packet handling."""

from __future__ import annotations

import logging
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from vibesensor.ingest.protocol_messages import HelloMessage
from vibesensor.ingest.protocol_packing import pack_data
from vibesensor.ingest.protocol_validator import MAX_SAMPLE_COUNT
from vibesensor.ingest.protocol_wire import DATA_ACK_STRUCT, DATA_HEADER_BYTES
from vibesensor.ingest.registry import DataUpdateResult, SensorRegistry
from vibesensor.ingest.udp_data_rx import DataDatagramProtocol


def _valid_packet(*, seq: int) -> bytes:
    return pack_data(
        bytes.fromhex("010203040506"),
        seq=seq,
        t0_us=seq * 1_000,
        samples=np.zeros((4, 3), dtype=np.int16),
    )


def _packet_with_oversized_sample_count() -> bytes:
    packet = bytearray(_valid_packet(seq=7))
    struct.pack_into("<H", packet, DATA_HEADER_BYTES - 2, MAX_SAMPLE_COUNT + 1)
    return bytes(packet)


class _FailFirstTransport:
    def __init__(self) -> None:
        self.sent: list[tuple[bytes, tuple[str, int]]] = []
        self._failed = False

    def sendto(self, data: bytes, addr: tuple[str, int]) -> None:
        if not self._failed:
            self._failed = True
            raise OSError("boom")
        self.sent.append((data, addr))

    def close(self) -> None:
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "packet",
    [
        _valid_packet(seq=3)[:-1],
        _packet_with_oversized_sample_count(),
    ],
    ids=["truncated-data", "oversized-sample-count"],
)
async def test_datagram_received_rejects_malformed_or_oversized_packets(
    packet: bytes,
    fake_transport,
    drain_queue,
) -> None:
    registry = Mock()
    processor = Mock()
    proto = DataDatagramProtocol(registry=registry, processor=processor, queue_maxsize=8)
    proto.connection_made(fake_transport)

    proto.datagram_received(packet, ("127.0.0.1", 12345))
    await drain_queue(proto)

    registry.note_parse_error.assert_called_once_with("010203040506")
    registry.update_from_data.assert_not_called()
    processor.ingest.assert_not_called()
    assert fake_transport.sent == []


@pytest.mark.asyncio
async def test_duplicate_packet_is_acked_but_not_ingested(
    fake_transport,
    drain_queue,
) -> None:
    registry = SensorRegistry()
    registry.update_from_hello(
        HelloMessage(
            sensor_id=bytes.fromhex("010203040506"),
            control_port=9010,
            sample_rate_hz=800,
            name="node-1",
            firmware_version="fw",
        ),
        ("127.0.0.1", 12345),
        now=1.0,
    )
    processor = Mock()
    proto = DataDatagramProtocol(registry=registry, processor=processor, queue_maxsize=8)
    proto.connection_made(fake_transport)

    # A retransmitted frame: the sensor sends seq 42 again after its ACK was lost.
    proto.datagram_received(_valid_packet(seq=42), ("127.0.0.1", 12345))
    proto.datagram_received(_valid_packet(seq=42), ("127.0.0.1", 12345))

    await drain_queue(proto)

    assert processor.ingest.call_count == 1
    acked_sequences = [DATA_ACK_STRUCT.unpack(data)[-1] for data, _addr in fake_transport.sent]
    assert acked_sequences == [42, 42]
    record = registry.get("010203040506")
    assert record is not None
    assert (record.frames_total, record.duplicates_received) == (1, 1)


@pytest.mark.asyncio
async def test_ack_send_failure_logs_and_continues_draining_queue(
    caplog: pytest.LogCaptureFixture,
    drain_queue,
) -> None:
    registry = Mock()
    registry.update_from_data.side_effect = [DataUpdateResult(), DataUpdateResult()]
    registry.get.return_value = SimpleNamespace(sample_rate_hz=800)
    processor = Mock()
    transport = _FailFirstTransport()
    proto = DataDatagramProtocol(registry=registry, processor=processor, queue_maxsize=8)
    proto.connection_made(transport)

    proto.datagram_received(_valid_packet(seq=1), ("127.0.0.1", 12345))
    proto.datagram_received(_valid_packet(seq=2), ("127.0.0.1", 12345))

    with caplog.at_level(logging.WARNING, logger="vibesensor.ingest.udp_data_rx"):
        await drain_queue(proto)

    assert processor.ingest.call_count == 2
    assert [DATA_ACK_STRUCT.unpack(data)[-1] for data, _addr in transport.sent] == [2]
    assert any("failed to send DATA_ACK" in record.message for record in caplog.records)
