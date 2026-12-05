"""UDP control-plane coverage for ACK handling, HELLO_ACK behavior, and shutdown."""

from __future__ import annotations

import logging
import struct
from pathlib import Path

import pytest

from vibesensor.ingest.protocol_messages import HelloMessage
from vibesensor.ingest.protocol_packing import pack_ack, pack_ack_sync_clock, pack_hello
from vibesensor.ingest.protocol_parsing import parse_cmd
from vibesensor.ingest.protocol_wire import HELLO_CAP_EXPLICIT_ACK, MSG_HELLO_ACK
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.ingest.udp_control_tx import ControlDatagramProtocol, UDPControlPlane


def _make_registry() -> SensorRegistry:
    return SensorRegistry()


@pytest.mark.parametrize(
    "sensor_id_input",
    [
        "aabbccddeeff",
        "aa:bb:cc:dd:ee:ff",
    ],
)
def test_send_identify_accepts_hex_and_mac_sensor_ids(
    tmp_path: Path,
    sensor_id_input: str,
    fake_transport,
) -> None:
    sensor_hex = "aabbccddeeff"
    registry = _make_registry()
    registry.update_from_hello(
        HelloMessage(
            sensor_id=bytes.fromhex(sensor_hex),
            control_port=9010,
            sample_rate_hz=800,
            name="node",
            firmware_version="fw",
        ),
        ("127.0.0.1", 54000),
        now=1.0,
    )

    plane = UDPControlPlane(registry=registry, bind_host="127.0.0.1", bind_port=9001)
    plane.transport = fake_transport

    ok, cmd_seq = plane.send_identify(sensor_id_input, 1500)

    assert ok is True
    assert isinstance(cmd_seq, int)
    assert fake_transport.sent
    payload, addr = fake_transport.sent[0]
    assert addr == ("127.0.0.1", 9010)

    cmd = parse_cmd(payload)
    assert cmd.sensor_id.hex() == sensor_hex
    assert cmd.cmd_seq == cmd_seq


def test_control_datagram_programming_bug_propagates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sensor_hex = "aabbccddeeff"
    registry = _make_registry()
    protocol = ControlDatagramProtocol(registry, lambda _sensor_id: None)
    packet = pack_ack(bytes.fromhex(sensor_hex), cmd_seq=7, status=0)

    def boom(_: bytes) -> object:
        raise RuntimeError("boom")

    monkeypatch.setattr("vibesensor.ingest.udp_control_tx.parse_ack", boom)

    with pytest.raises(RuntimeError, match="boom"):
        protocol.datagram_received(packet, ("127.0.0.1", 9001))

    assert registry.get(sensor_hex) is None


def test_control_datagram_operational_error_is_logged_and_counted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sensor_hex = "aabbccddeeff"
    registry = _make_registry()
    registry.update_from_hello(
        HelloMessage(
            sensor_id=bytes.fromhex(sensor_hex),
            control_port=9010,
            sample_rate_hz=800,
            name="node",
            firmware_version="fw",
        ),
        ("127.0.0.1", 54000),
        now=1.0,
    )
    protocol = ControlDatagramProtocol(registry, lambda _sensor_id: None)
    packet = pack_ack(bytes.fromhex(sensor_hex), cmd_seq=7, status=0)

    def raise_oserror(_ack: object, _now_ts: float, *, now_mono: float | None = None) -> None:
        raise OSError("socket boom")

    monkeypatch.setattr(registry, "update_from_ack", raise_oserror)

    with caplog.at_level(logging.WARNING):
        protocol.datagram_received(packet, ("127.0.0.1", 9001))

    record = registry.get(sensor_hex)
    assert record is not None
    assert record.parse_errors == 1
    assert "Unexpected error processing control datagram" in caplog.text


def test_control_datagram_sends_hello_ack_for_capable_firmware(
    tmp_path: Path,
    fake_transport,
) -> None:
    registry = _make_registry()
    plane = UDPControlPlane(registry=registry, bind_host="127.0.0.1", bind_port=9001)
    plane.transport = fake_transport
    protocol = plane.protocol
    protocol.transport = fake_transport
    packet = pack_hello(
        sensor_id=bytes.fromhex("aabbccddeeff"),
        control_port=9010,
        sample_rate_hz=800,
        name="node",
        frame_samples=200,
        firmware_version="fw",
        capabilities=HELLO_CAP_EXPLICIT_ACK,
    )

    protocol.datagram_received(packet, ("127.0.0.1", 54000))

    payload, addr = fake_transport.sent[0]
    assert payload[0] == MSG_HELLO_ACK
    assert addr == ("127.0.0.1", 9010)


def test_close_closes_transport_once_and_clears_reference(tmp_path: Path, fake_transport) -> None:
    registry = _make_registry()
    plane = UDPControlPlane(registry=registry, bind_host="127.0.0.1", bind_port=9001)
    plane.transport = fake_transport

    plane.close()

    assert fake_transport.closed is True
    assert plane.transport is None


def test_broadcast_sync_clock_rolls_ack_timestamps_into_next_sync_payload(
    tmp_path: Path,
    fake_transport,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sensor_hex = "aabbccddeeff"
    registry = _make_registry()
    registry.update_from_hello(
        HelloMessage(
            sensor_id=bytes.fromhex(sensor_hex),
            control_port=9010,
            sample_rate_hz=800,
            name="node",
            firmware_version="fw",
        ),
        ("127.0.0.1", 54000),
        now=1.0,
    )
    plane = UDPControlPlane(registry=registry, bind_host="127.0.0.1", bind_port=9001)
    plane.transport = fake_transport

    current_mono = [1.0]
    monkeypatch.setattr(
        "vibesensor.ingest.udp_control_tx.time.monotonic",
        lambda: current_mono[0],
    )
    monkeypatch.setattr("vibesensor.ingest.udp_control_tx.time.time", lambda: 1000.0)

    assert plane.broadcast_sync_clock() == 1
    first_payload, _addr = fake_transport.sent[-1]
    first_cmd = parse_cmd(first_payload)
    first_server_time_us, first_offset_us, first_round_trip_us = struct.unpack(
        "<QqI", first_cmd.params
    )
    assert (first_server_time_us, first_offset_us, first_round_trip_us) == (1_000_000, 0, 0)

    current_mono[0] = 1.0045
    ack_packet = pack_ack_sync_clock(
        bytes.fromhex(sensor_hex),
        cmd_seq=first_cmd.cmd_seq,
        device_receive_us=997_000,
        device_send_us=997_500,
    )
    plane.protocol.datagram_received(ack_packet, ("127.0.0.1", 9010))

    record = registry.get(sensor_hex)
    assert record is not None
    assert record.sync_offset_us == 5_000
    assert record.sync_rtt_us == 4_000
    assert record.last_sync_monotonic_us == 1_004_500
    # The first sync carried no offset yet, so nothing has been applied on the sensor.
    assert record.clock_offset_applied is False

    current_mono[0] = 2.0
    assert plane.broadcast_sync_clock() == 1
    second_payload, _addr = fake_transport.sent[-1]
    second_cmd = parse_cmd(second_payload)
    second_server_time_us, second_offset_us, second_round_trip_us = struct.unpack(
        "<QqI", second_cmd.params
    )
    assert (second_server_time_us, second_offset_us, second_round_trip_us) == (
        2_000_000,
        5_000,
        4_000,
    )

    plane.close()

    assert fake_transport.closed is True
    assert plane.transport is None


def test_an_offset_without_a_measured_round_trip_is_not_counted_as_applied(
    fake_transport,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sensor applies a carried offset only with a round trip above zero; a
    measured 0 us round trip goes out as zero, so the sensor stays on device time."""
    sensor_hex = "aabbccddeeff"
    registry = _make_registry()
    registry.update_from_hello(
        HelloMessage(
            sensor_id=bytes.fromhex(sensor_hex),
            control_port=9010,
            sample_rate_hz=800,
            name="node",
            firmware_version="fw",
        ),
        ("127.0.0.1", 54000),
        now=1.0,
    )
    plane = UDPControlPlane(registry=registry, bind_host="127.0.0.1", bind_port=9001)
    plane.transport = fake_transport
    current_mono = [1.0]
    monkeypatch.setattr("vibesensor.ingest.udp_control_tx.time.monotonic", lambda: current_mono[0])

    def ack(cmd_seq: int) -> None:
        # The sensor held the command for the whole exchange: no round trip left.
        plane.protocol.datagram_received(
            pack_ack_sync_clock(
                bytes.fromhex(sensor_hex),
                cmd_seq=cmd_seq,
                device_receive_us=997_000,
                device_send_us=1_001_500,
            ),
            ("127.0.0.1", 9010),
        )

    assert plane.send_sync_clock(sensor_hex) is True
    current_mono[0] = 1.0045
    ack(parse_cmd(fake_transport.sent[-1][0]).cmd_seq)
    follow_up = parse_cmd(fake_transport.sent[-1][0])
    _server_time_us, offset_us, round_trip_us = struct.unpack("<QqI", follow_up.params)
    assert (offset_us, round_trip_us) == (3_000, 0)

    ack(follow_up.cmd_seq)

    record = registry.get(sensor_hex)
    assert record is not None
    assert record.clock_offset_applied is False


@pytest.mark.asyncio
async def test_a_sensor_says_hello_and_is_identified_over_real_sockets() -> None:
    import asyncio
    import socket

    from vibesensor.ingest.protocol_parsing import parse_hello_ack
    from vibesensor.ingest.protocol_wire import CMD_IDENTIFY, CMD_SYNC_CLOCK

    sensor_hex = "aabbccddeeff"
    plane = UDPControlPlane(registry=_make_registry(), bind_host="127.0.0.1", bind_port=0)
    await plane.start()
    assert plane.transport is not None
    server_addr = plane.transport.get_extra_info("sockname")
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sensor:
        sensor.bind(("127.0.0.1", 0))
        sensor.setblocking(False)
        control_port = sensor.getsockname()[1]
        try:
            assert plane.send_identify(sensor_hex, 1000) == (False, None)

            sensor.sendto(
                pack_hello(bytes.fromhex(sensor_hex), control_port, 800, "front-left"),
                server_addr,
            )
            hello_ack = await asyncio.wait_for(loop.sock_recv(sensor, 512), timeout=5)
            assert parse_hello_ack(hello_ack).sensor_id.hex() == sensor_hex
            # A sensor seen for the first time is clock-synced at once.
            sync = parse_cmd(await asyncio.wait_for(loop.sock_recv(sensor, 512), timeout=5))
            assert (sync.sensor_id.hex(), sync.cmd_id) == (sensor_hex, CMD_SYNC_CLOCK)

            ok, cmd_seq = plane.send_identify("AA:BB:CC:DD:EE:FF", 1500)
            command = parse_cmd(await asyncio.wait_for(loop.sock_recv(sensor, 512), timeout=5))
            assert ok is True
            assert (command.sensor_id.hex(), command.cmd_id, command.cmd_seq) == (
                sensor_hex,
                CMD_IDENTIFY,
                cmd_seq,
            )
            assert plane.send_identify("not-a-sensor-id", 1500) == (False, None)
            assert plane.send_identify("112233445566", 1500) == (False, None)
        finally:
            plane.close()
    assert plane.send_identify(sensor_hex, 1500) == (False, None)
