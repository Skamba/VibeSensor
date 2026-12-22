"""Live counters of the ingest path: UDP intake, raw capture and WebSocket publishing."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from threading import RLock
from typing import Literal

__all__ = [
    "IngestDiagnosticsCollector",
    "RawCaptureRuntimeSnapshot",
    "SensorIngestRuntimeSnapshot",
    "UdpIngestRuntimeSnapshot",
    "WsPublishRuntimeSnapshot",
]

type RawCapturePressureState = Literal["ok", "warn", "degraded"]


def _ms(value_s: float) -> float:
    return round(value_s * 1000.0, 3)


@dataclass(slots=True)
class SensorIngestRuntimeSnapshot:
    processed_packets: int = 0
    processed_samples: int = 0
    estimated_ingest_hz: float = 0.0
    late_packets: int = 0
    last_packet_queue_age_ms: float = 0.0
    last_ack_latency_ms: float = 0.0


@dataclass(slots=True)
class _QueueDepth:
    queue_depth: int = 0
    queue_max_depth: int = 0

    def note_depth(self, depth: int) -> None:
        self.queue_depth = depth
        self.queue_max_depth = max(self.queue_max_depth, depth)


@dataclass(slots=True)
class UdpIngestRuntimeSnapshot(_QueueDepth):
    enqueued_datagrams: int = 0
    dropped_datagrams: int = 0
    processed_datagrams: int = 0
    last_packet_queue_age_ms: float = 0.0
    max_packet_queue_age_ms: float = 0.0
    last_ack_latency_ms: float = 0.0
    max_ack_latency_ms: float = 0.0


@dataclass(slots=True)
class RawCaptureRuntimeSnapshot(_QueueDepth):
    dropped_chunks: int = 0
    write_error_chunks: int = 0
    pressure_state: RawCapturePressureState = "ok"


@dataclass(slots=True)
class WsPublishRuntimeSnapshot:
    active_connections: int = 0
    total_publish_ticks: int = 0
    last_publish_duration_ms: float = 0.0
    max_publish_duration_ms: float = 0.0


class IngestDiagnosticsCollector:
    """Counts what the ingest threads report; each ``*_snapshot`` returns a copy."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._udp = UdpIngestRuntimeSnapshot()
        self._raw_capture = RawCaptureRuntimeSnapshot()
        self._ws = WsPublishRuntimeSnapshot()
        self._sensors: dict[str, SensorIngestRuntimeSnapshot] = {}
        self._last_ingest_mono_s: dict[str, float] = {}

    def _sensor(self, sensor_id: str) -> SensorIngestRuntimeSnapshot:
        return self._sensors.setdefault(sensor_id, SensorIngestRuntimeSnapshot())

    def note_udp_queue_depth(self, depth: int) -> None:
        with self._lock:
            self._udp.note_depth(depth)

    def note_udp_enqueued(self, depth: int) -> None:
        with self._lock:
            self._udp.enqueued_datagrams += 1
            self._udp.note_depth(depth)

    def note_udp_drop(self, depth: int) -> None:
        with self._lock:
            self._udp.dropped_datagrams += 1
            self._udp.note_depth(depth)

    def note_udp_processed(
        self,
        *,
        sensor_id: str,
        sample_count: int,
        queue_age_s: float,
        ack_latency_s: float,
        processed_at_mono_s: float,
        count_for_ingest: bool,
    ) -> None:
        """Count one datagram; *count_for_ingest* is false for a duplicate or late one."""
        with self._lock:
            udp, sensor = self._udp, self._sensor(sensor_id)
            udp.processed_datagrams += 1
            udp.last_packet_queue_age_ms = sensor.last_packet_queue_age_ms = _ms(queue_age_s)
            udp.last_ack_latency_ms = sensor.last_ack_latency_ms = _ms(ack_latency_s)
            udp.max_packet_queue_age_ms = max(
                udp.max_packet_queue_age_ms, udp.last_packet_queue_age_ms
            )
            udp.max_ack_latency_ms = max(udp.max_ack_latency_ms, udp.last_ack_latency_ms)
            if not count_for_ingest:
                return
            previous_mono_s = self._last_ingest_mono_s.get(sensor_id)
            if previous_mono_s is not None and processed_at_mono_s > previous_mono_s:
                sensor.estimated_ingest_hz = round(
                    sample_count / (processed_at_mono_s - previous_mono_s), 3
                )
            self._last_ingest_mono_s[sensor_id] = processed_at_mono_s
            sensor.processed_packets += 1
            sensor.processed_samples += sample_count

    def note_late_packet(self, *, sensor_id: str) -> None:
        with self._lock:
            self._sensor(sensor_id).late_packets += 1

    def forget_sensors(self, sensor_ids: Iterable[str]) -> None:
        """Drop the per-sensor counters of sensors the registry evicted."""
        with self._lock:
            for sensor_id in sensor_ids:
                self._sensors.pop(sensor_id, None)
                self._last_ingest_mono_s.pop(sensor_id, None)

    def note_raw_capture_queue_depth(self, depth: int) -> None:
        with self._lock:
            self._raw_capture.note_depth(depth)

    def note_raw_capture_drop(self, *, depth: int) -> None:
        with self._lock:
            self._raw_capture.dropped_chunks += 1
            self._raw_capture.note_depth(depth)

    def note_raw_capture_write_error(self) -> None:
        with self._lock:
            self._raw_capture.write_error_chunks += 1

    def note_ws_publish(self, *, connection_count: int, duration_s: float) -> None:
        with self._lock:
            ws = self._ws
            ws.active_connections = connection_count
            ws.total_publish_ticks += 1
            ws.last_publish_duration_ms = _ms(duration_s)
            ws.max_publish_duration_ms = max(
                ws.max_publish_duration_ms, ws.last_publish_duration_ms
            )

    def udp_snapshot(self) -> UdpIngestRuntimeSnapshot:
        with self._lock:
            return replace(self._udp)

    def raw_capture_snapshot(self) -> RawCaptureRuntimeSnapshot:
        with self._lock:
            return replace(self._raw_capture, pressure_state=_pressure_state(self._raw_capture))

    def ws_publish_snapshot(self) -> WsPublishRuntimeSnapshot:
        with self._lock:
            return replace(self._ws)

    def sensor_snapshots(self) -> dict[str, SensorIngestRuntimeSnapshot]:
        with self._lock:
            return {sensor_id: replace(sensor) for sensor_id, sensor in self._sensors.items()}


def _pressure_state(raw_capture: RawCaptureRuntimeSnapshot) -> RawCapturePressureState:
    if raw_capture.write_error_chunks > 0 or raw_capture.dropped_chunks >= 10:
        return "degraded"
    if (
        raw_capture.dropped_chunks > 0
        or raw_capture.queue_depth > 0
        or raw_capture.queue_max_depth >= 1024
    ):
        return "warn"
    return "ok"
