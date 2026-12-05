"""UDP control transmitter — sends command/ack messages to ESP32 sensors.

``UDPControlTxProtocol`` is an asyncio ``DatagramProtocol`` that builds and
transmits binary control frames (``CmdMessage``, ``AckMessage``) to sensor
nodes over the control UDP socket.
"""

from __future__ import annotations

import asyncio
import logging
import random
import threading
import time
from collections.abc import Callable
from typing import cast

from vibesensor.common.exceptions import ProtocolError
from vibesensor.ingest.protocol_messages import extract_sensor_id_hex, parse_sensor_id
from vibesensor.ingest.protocol_packing import (
    pack_cmd_identify,
    pack_cmd_sync_clock,
    pack_hello_ack,
)
from vibesensor.ingest.protocol_parsing import parse_ack, parse_hello
from vibesensor.ingest.protocol_validator import ProtocolVersionMismatch
from vibesensor.ingest.protocol_wire import MSG_ACK, MSG_DATA_ACK, MSG_HELLO
from vibesensor.ingest.registry import SensorRegistry

LOGGER = logging.getLogger(__name__)

__all__ = ["UDPControlPlane"]

_US_PER_SEC: int = 1_000_000


class ControlDatagramProtocol(asyncio.DatagramProtocol):
    def __init__(self, registry: SensorRegistry, sync_clock_now: Callable[[str], object]):
        self.registry = registry
        self.transport: asyncio.DatagramTransport | None = None
        # Starts a clock-sync exchange with one sensor outside the periodic broadcast.
        self._sync_clock_now = sync_clock_now

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast("asyncio.DatagramTransport", transport)

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if not data:
            return
        msg_type = data[0]
        now_ts = time.time()
        registry = self.registry

        try:
            if msg_type == MSG_HELLO:
                hello = parse_hello(data)
                sync_due = registry.update_from_hello(hello, addr, now_ts)
                if self.transport is not None:
                    self.transport.sendto(
                        pack_hello_ack(hello.sensor_id),
                        (addr[0], hello.control_port),
                    )
                if sync_due:
                    self._sync_clock_now(hello.sensor_id.hex())
            elif msg_type == MSG_ACK:
                ack = parse_ack(data)
                # Clock-sync commands are acknowledged every couple of seconds; only a
                # rejected command is worth a journal line.
                LOGGER.log(
                    logging.DEBUG if ack.status == 0 else logging.WARNING,
                    "ACK from %s: cmd_seq=%s status=%s",
                    addr,
                    ack.cmd_seq,
                    ack.status,
                )
                if registry.update_from_ack(ack, now_ts, now_mono=time.monotonic()):
                    self._sync_clock_now(ack.sensor_id.hex())
            elif msg_type == MSG_DATA_ACK:
                return
        except ProtocolVersionMismatch as exc:
            sensor_id = extract_sensor_id_hex(data)
            LOGGER.warning(
                "Control protocol version mismatch from %s (sensor=%s): %s",
                addr,
                sensor_id,
                exc,
            )
            registry.note_parse_error(sensor_id)
        except ProtocolError as exc:
            sensor_id = extract_sensor_id_hex(data)
            LOGGER.debug("Control parse error from %s (sensor=%s): %s", addr, sensor_id, exc)
            registry.note_parse_error(sensor_id)
        except (ValueError, KeyError, OSError):
            sensor_id = extract_sensor_id_hex(data)
            LOGGER.warning(
                "Unexpected error processing control datagram from %s (sensor=%s); "
                "dropping packet to keep listener alive.",
                addr,
                sensor_id,
                exc_info=True,
            )
            registry.note_parse_error(sensor_id)


class UDPControlPlane:
    """Manages the control UDP socket: receives ACKs, sends commands to sensors."""

    def __init__(self, registry: SensorRegistry, bind_host: str, bind_port: int):
        self.registry = registry
        self.bind_host = bind_host
        self.bind_port = bind_port
        self.protocol = ControlDatagramProtocol(registry, self.send_sync_clock)
        self.transport: asyncio.DatagramTransport | None = None
        self._cmd_seq = random.randint(1, 1_000_000)
        self._cmd_seq_lock = threading.Lock()

    def _next_cmd_seq(self) -> int:
        """Atomically increment and return the next command sequence number."""
        with self._cmd_seq_lock:
            self._cmd_seq = (self._cmd_seq + 1) & 0xFFFFFFFF
            return self._cmd_seq

    async def start(self) -> None:
        """Bind the control UDP socket and start listening for ACKs."""
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(
            lambda: self.protocol,
            local_addr=(self.bind_host, self.bind_port),
        )
        self.transport = transport

    def close(self) -> None:
        """Close the control UDP transport if open."""
        if self.transport is not None:
            self.transport.close()
            self.transport = None

    def send_identify(self, sensor_id: str, duration_ms: int) -> tuple[bool, int | None]:
        if self.transport is None:
            return False, None
        try:
            normalized_sensor_id = parse_sensor_id(sensor_id).hex()
        except ValueError:
            return False, None

        record = self.registry.get(normalized_sensor_id)
        if record is None or record.control_addr is None:
            return False, None

        seq = self._next_cmd_seq()
        payload = pack_cmd_identify(bytes.fromhex(record.sensor_id), seq, duration_ms)
        self.transport.sendto(payload, record.control_addr)
        return True, seq

    def broadcast_sync_clock(self) -> int:
        """Send a clock-sync command to every active sensor.

        Returns the number of sensors that received the message. Call it on the
        event loop, as every send on the control transport: the transport is not
        thread-safe, and a sensor's ACK (handled on the loop) is matched only to
        an exchange already marked as sent.
        """
        sensor_ids = self.registry.active_sensor_ids()
        return sum(self.send_sync_clock(sensor_id) for sensor_id in sensor_ids)

    def send_sync_clock(self, sensor_id: str) -> bool:
        """Send one sensor a clock-sync command carrying the current offset estimate."""
        transport = self.transport
        record = self.registry.get(sensor_id)
        if transport is None or record is None or record.control_addr is None:
            return False
        seq = self._next_cmd_seq()
        server_time_us = int(time.monotonic() * _US_PER_SEC)
        round_trip_us = record.sync_rtt_us or 0
        transport.sendto(
            pack_cmd_sync_clock(
                bytes.fromhex(record.sensor_id),
                seq,
                server_time_us,
                applied_offset_us=record.sync_offset_us or 0,
                round_trip_us=round_trip_us,
            ),
            record.control_addr,
        )
        # Sensors apply the carried offset only once it has a measured round trip.
        self.registry.mark_sync_sent(
            record.sensor_id,
            seq,
            sync_send_us=server_time_us,
            sync_applies_offset=record.sync_offset_us is not None and round_trip_us > 0,
        )
        return True
