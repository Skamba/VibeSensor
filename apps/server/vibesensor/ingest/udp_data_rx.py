"""UDP data receiver: takes in the sensors' DATA frames.

Datagrams are queued as they arrive and handled one by one by a consumer task:
the registry sorts out duplicates, late frames and restarts, then the samples go
to live processing and raw capture and the sensor gets its acknowledgement.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from vibesensor.common.exceptions import ProtocolError
from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
from vibesensor.ingest.protocol_messages import DataMessage, extract_sensor_id_hex
from vibesensor.ingest.protocol_packing import pack_data_ack
from vibesensor.ingest.protocol_parsing import ProtocolVersionMismatch, parse_data
from vibesensor.ingest.protocol_wire import MSG_DATA
from vibesensor.ingest.registry import SensorRegistry

if TYPE_CHECKING:
    from vibesensor.live.processor import SignalProcessor
    from vibesensor.recording.raw_capture_writer import RunRawCaptureWriter

LOGGER = logging.getLogger(__name__)

_QUEUE_DROP_LOG_INTERVAL_S = 2.0


class DataDatagramProtocol(asyncio.DatagramProtocol):
    """asyncio ``DatagramProtocol`` that ingests UDP sensor data frames."""

    def __init__(
        self,
        registry: SensorRegistry,
        processor: SignalProcessor,
        raw_capture_sink: RunRawCaptureWriter | None = None,
        ingest_diagnostics: IngestDiagnosticsCollector | None = None,
        queue_maxsize: int = 1024,
        sync_clock_now: Callable[[str], object] | None = None,
    ):
        self.registry = registry
        self.processor = processor
        self._raw_capture_sink = raw_capture_sink
        # Starts a clock-sync exchange with one sensor (``UDPControlPlane.send_sync_clock``).
        self._sync_clock_now = sync_clock_now
        self._ingest_diagnostics = ingest_diagnostics or IngestDiagnosticsCollector()
        self.transport: asyncio.DatagramTransport | None = None
        self._queue: asyncio.Queue[tuple[bytes, tuple[str, int], float]] = asyncio.Queue(
            maxsize=max(1, queue_maxsize),
        )
        self._last_queue_drop_log_ts = 0.0
        self._suppressed_queue_drop_warnings = 0

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        """Store the transport reference when the datagram endpoint is established."""
        self.transport = cast("asyncio.DatagramTransport", transport)

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        """Enqueue an incoming DATA datagram for background processing."""
        if not data or data[0] != MSG_DATA:
            return
        try:
            self._queue.put_nowait((data, addr, time.monotonic()))
        except asyncio.QueueFull:
            sensor_id = extract_sensor_id_hex(data)
            self.registry.note_server_queue_drop(sensor_id)
            self._ingest_diagnostics.note_udp_drop(self._queue.qsize())
            self._log_queue_drop(addr, sensor_id)
        else:
            self._ingest_diagnostics.note_udp_enqueued(self._queue.qsize())

    def _log_queue_drop(self, addr: tuple[str, int], sensor_id: str | None) -> None:
        """Warn of a dropped packet, at most once per ``_QUEUE_DROP_LOG_INTERVAL_S``."""
        now = time.monotonic()
        if now - self._last_queue_drop_log_ts < _QUEUE_DROP_LOG_INTERVAL_S:
            self._suppressed_queue_drop_warnings += 1
            return
        suppressed = self._suppressed_queue_drop_warnings
        self._suppressed_queue_drop_warnings = 0
        self._last_queue_drop_log_ts = now
        LOGGER.warning(
            "UDP ingest queue full; dropping packet from %s (sensor=%s)%s",
            addr,
            sensor_id,
            f"; suppressed {suppressed} additional drop warnings" if suppressed else "",
        )

    async def process_queue(self) -> None:
        """Consume the ingestion queue until cancelled, processing each datagram."""
        while True:
            data, addr, received_mono_s = await self._queue.get()
            try:
                self._ingest_diagnostics.note_udp_queue_depth(self._queue.qsize())
                self._process_datagram(data, addr, received_mono_s=received_mono_s)
            finally:
                self._queue.task_done()

    def _process_datagram(
        self, data: bytes, addr: tuple[str, int], *, received_mono_s: float
    ) -> None:
        started_mono_s = time.monotonic()
        try:
            msg = parse_data(data)
        except ProtocolError as exc:
            sensor_id = extract_sensor_id_hex(data)
            if isinstance(exc, ProtocolVersionMismatch):
                LOGGER.warning(
                    "DATA version mismatch from %s (sensor=%s): %s", addr, sensor_id, exc
                )
            else:
                LOGGER.debug("DATA parse error from %s (sensor=%s): %s", addr, sensor_id, exc)
            self.registry.note_parse_error(sensor_id)
            return

        sensor_id = msg.sensor_id.hex()
        result = self.registry.update_from_data(msg, addr, now_mono=received_mono_s)
        if result.sync_due and self._sync_clock_now is not None:
            self._sync_clock_now(sensor_id)
        if result.reset_detected:
            LOGGER.warning("Sensor reset detected for %s — flushing FFT buffer", sensor_id)
            self.processor.flush_sensor_buffer(sensor_id)
        if result.is_late:
            self._ingest_diagnostics.note_late_packet(sensor_id=sensor_id)
        if not result.is_duplicate:
            self._take_in_samples(
                sensor_id, msg, is_late=result.is_late, clock_synced=result.clock_synced
            )
        self._send_data_ack(msg, addr)
        acknowledged_mono_s = time.monotonic()
        self._ingest_diagnostics.note_udp_processed(
            sensor_id=sensor_id,
            sample_count=msg.sample_count,
            queue_age_s=max(0.0, started_mono_s - received_mono_s),
            ack_latency_s=max(0.0, acknowledged_mono_s - received_mono_s),
            processed_at_mono_s=acknowledged_mono_s,
            count_for_ingest=not result.is_duplicate and not result.is_late,
        )

    def _take_in_samples(
        self, sensor_id: str, msg: DataMessage, *, is_late: bool, clock_synced: bool
    ) -> None:
        """Give a new frame to live processing and to raw capture."""
        record = self.registry.get(sensor_id)
        sample_rate_hz = record.sample_rate_hz if record is not None else None
        if not is_late:
            self.processor.ingest(
                sensor_id,
                msg.samples,
                sample_rate_hz=sample_rate_hz,
                # Before clock sync, t0 is the sensor's own uptime, not server time.
                t0_us=msg.t0_us if clock_synced else None,
            )
        raw_capture = self._raw_capture_sink
        if raw_capture is None:
            return
        if is_late:
            raw_capture.note_late_packet_loss(sensor_id=sensor_id)
        if clock_synced:
            raw_capture.capture_raw_samples(
                sensor_id=sensor_id,
                sample_rate_hz=sample_rate_hz,
                t0_us=msg.t0_us,
                samples=msg.samples,
            )
        else:
            # Raw capture is aligned on the server clock, so a sensor's chunks
            # start at its first frame stamped after clock sync.
            raw_capture.note_presync_chunk(sensor_id=sensor_id)

    def _send_data_ack(self, msg: DataMessage, addr: tuple[str, int]) -> None:
        if self.transport is None:
            return
        try:
            self.transport.sendto(pack_data_ack(msg.sensor_id, msg.seq), addr)
        except OSError:
            LOGGER.warning(
                "Error processing datagram from %s (sensor=%s): failed to send DATA_ACK",
                addr,
                msg.sensor_id.hex(),
                exc_info=True,
            )


async def start_udp_data_receiver(
    host: str,
    port: int,
    registry: SensorRegistry,
    processor: SignalProcessor,
    raw_capture_sink: RunRawCaptureWriter | None = None,
    ingest_diagnostics: IngestDiagnosticsCollector | None = None,
    queue_maxsize: int = 1024,
    sync_clock_now: Callable[[str], object] | None = None,
) -> tuple[asyncio.DatagramTransport, DataDatagramProtocol]:
    """Bind the UDP data socket; the caller runs the protocol's ``process_queue``."""
    protocol = DataDatagramProtocol(
        registry=registry,
        processor=processor,
        raw_capture_sink=raw_capture_sink,
        ingest_diagnostics=ingest_diagnostics,
        queue_maxsize=queue_maxsize,
        sync_clock_now=sync_clock_now,
    )
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: protocol, local_addr=(host, port)
    )
    return transport, protocol
