"""Runtime health snapshot assembly for the HTTP health endpoint."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from vibesensor.common.root_side import inspect_root_side
from vibesensor.domain.sensor_firmware import firmware_status
from vibesensor.health.state import RuntimeHealthState
from vibesensor.health.verdict import evaluate_health
from vibesensor.ingest.diagnostics import (
    ClientIngestRuntimeSnapshot,
    IngestDiagnosticsCollector,
)
from vibesensor.ingest.registry import ClientRecord
from vibesensor.live.processing_loop import ProcessingLoopState
from vibesensor.power.monitor import PowerSnapshot
from vibesensor.web.models.health import (
    HealthDataLossResponse,
    HealthIngestClientResponse,
    HealthRecentDataLossResponse,
    HealthResponse,
    HealthSubsystemResponse,
)

if TYPE_CHECKING:
    from vibesensor.ingest.registry import ClientRegistry
    from vibesensor.live.processor import SignalProcessor
    from vibesensor.recording.recorder import RunRecorder

__all__ = ["build_system_health_snapshot"]


def build_system_health_snapshot(
    loop_state: ProcessingLoopState,
    health_state: RuntimeHealthState,
    processor: SignalProcessor,
    registry: ClientRegistry,
    run_recorder: RunRecorder,
    ingest_diagnostics: IngestDiagnosticsCollector,
    bundled_firmware_version: str,
    power: PowerSnapshot,
) -> HealthResponse:
    """Assemble the ``/api/health`` response from the runtime collaborators.

    The verdict (``status``, ``degradation_reasons``, ``subsystems``) comes from
    ``health.verdict.evaluate_health``; this function gathers its inputs and
    serialises them. ``bundled_firmware_version`` is the sensor firmware this Pi
    flashes ("" when unknown).
    """

    def _coerce_duration(value: float | None) -> float:
        return value if value is not None else 0.0

    loss = registry.data_loss_snapshot()
    data_loss: HealthDataLossResponse = {
        "tracked_clients": loss["tracked_clients"],
        "affected_clients": loss["affected_clients"],
        "frames_dropped": loss["frames_dropped"],
        "buffer_overflow_drops": int(processor.buffer_overflow_drops()),
        "queue_overflow_drops": loss["queue_overflow_drops"],
        "server_queue_drops": loss["server_queue_drops"],
        "parse_errors": loss["parse_errors"],
    }
    recent = {
        **registry.recent_data_loss_snapshot(),
        "buffer_overflow_drops": int(processor.recent_buffer_overflow_drops()),
    }
    recent_data_loss: HealthRecentDataLossResponse = {
        "window_s": recent["window_s"],
        "frame_loss_clients": recent["frame_loss_clients"],
        "frames_dropped": recent["frames_dropped"],
        "expected_frames_dropped": recent["expected_frames_dropped"],
        "buffer_overflow_drops": recent["buffer_overflow_drops"],
        "queue_overflow_drops": recent["queue_overflow_drops"],
        "server_queue_drops": recent["server_queue_drops"],
        "parse_errors": recent["parse_errors"],
    }
    persistence = run_recorder.health_snapshot()
    runtime_clients = ingest_diagnostics.client_snapshots()
    udp_snapshot = ingest_diagnostics.udp_snapshot()
    raw_capture_snapshot = ingest_diagnostics.raw_capture_snapshot()
    ws_publish_snapshot = ingest_diagnostics.ws_publish_snapshot()
    # Root-side helpers older (or newer) than this release: hotspot repair and
    # Bluetooth OBD pairing may fail until an operator reinstalls them.
    root_side = inspect_root_side()
    ingest_clients = _ingest_clients(registry, runtime_clients, bundled_firmware_version)
    verdict = evaluate_health(
        health_state=health_state,
        loop_state=loop_state,
        recent_loss=recent,
        persistence=persistence,
        sensor_timing_states={
            record.timing_guard.state
            for client_id in registry.active_client_ids()
            if (record := registry.get(client_id)) is not None
        },
        raw_capture=raw_capture_snapshot,
        root_side_outdated=root_side.state == "outdated",
        sensor_firmware_outdated=any(
            row["firmware_status"] == "outdated" for row in ingest_clients
        ),
        power=power,
    )
    subsystems: dict[str, HealthSubsystemResponse] = {
        name: {"status": subsystem.status, "reason_codes": list(subsystem.reason_codes)}
        for name, subsystem in verdict.subsystems.items()
    }
    return {
        "status": verdict.status,
        "startup_state": health_state.startup_state,
        "startup_phase": health_state.startup_phase,
        "startup_error": health_state.startup_error,
        "startup_warnings": list(health_state.startup_warnings),
        "background_task_failures": dict(health_state.background_task_failures),
        "db_corruption_detected": health_state.db_corruption_detected,
        "history_db_quarantined": list(health_state.history_db_quarantined),
        "processing_state": loop_state.processing_state,
        "processing_failures": loop_state.processing_failure_count,
        "processing_failure_categories": dict(loop_state.processing_failure_categories),
        "processing_last_failure": loop_state.last_failure_message,
        "sample_rate_mismatch_count": len(loop_state.sample_rate_mismatch_logged),
        "frame_size_mismatch_count": len(loop_state.frame_size_mismatch_logged),
        "degradation_reasons": verdict.degradation_reasons,
        "subsystems": subsystems,
        "data_loss": data_loss,
        "recent_data_loss": recent_data_loss,
        "persistence": persistence,
        "intake_stats": processor.intake_stats(),
        "ingest": {
            "udp": {
                "queue_depth": udp_snapshot.queue_depth,
                "queue_max_depth": udp_snapshot.queue_max_depth,
                "enqueued_datagrams": udp_snapshot.enqueued_datagrams,
                "dropped_datagrams": udp_snapshot.dropped_datagrams,
                "processed_datagrams": udp_snapshot.processed_datagrams,
                "last_packet_queue_age_ms": udp_snapshot.last_packet_queue_age_ms,
                "max_packet_queue_age_ms": udp_snapshot.max_packet_queue_age_ms,
                "last_ack_latency_ms": udp_snapshot.last_ack_latency_ms,
                "max_ack_latency_ms": udp_snapshot.max_ack_latency_ms,
            },
            "raw_capture": {
                "queue_depth": raw_capture_snapshot.queue_depth,
                "queue_max_depth": raw_capture_snapshot.queue_max_depth,
                "dropped_chunks": raw_capture_snapshot.dropped_chunks,
                "write_error_chunks": raw_capture_snapshot.write_error_chunks,
                "pressure_state": raw_capture_snapshot.pressure_state,
            },
            "ws_publish": {
                "active_connections": ws_publish_snapshot.active_connections,
                "total_publish_ticks": ws_publish_snapshot.total_publish_ticks,
                "last_publish_duration_ms": ws_publish_snapshot.last_publish_duration_ms,
                "max_publish_duration_ms": ws_publish_snapshot.max_publish_duration_ms,
            },
            "clients": ingest_clients,
        },
        "root_side": {
            "state": root_side.state,
            "installed_digest": root_side.installed_digest,
            "expected_digest": root_side.expected_digest,
        },
        "power": power,
        "tick_duration_s": _coerce_duration(loop_state.last_tick_duration_s),
        "max_tick_duration_s": _coerce_duration(loop_state.max_tick_duration_s),
        "tick_count": loop_state.tick_count,
        "db_last_write_duration_s": _coerce_duration(run_recorder.last_write_duration_s),
        "db_max_write_duration_s": _coerce_duration(run_recorder.max_write_duration_s),
    }


def _ingest_clients(
    registry: ClientRegistry,
    runtime_clients: Mapping[str, ClientIngestRuntimeSnapshot],
    bundled_firmware_version: str,
) -> list[HealthIngestClientResponse]:
    """One row per active sensor and per sensor only the ingest path has seen, by id."""
    records = {
        client_id: record
        for client_id in registry.active_client_ids()
        if (record := registry.get(client_id)) is not None
    }
    rows = [
        _ingest_client_row(
            client_id,
            records.get(client_id),
            runtime_clients.get(client_id),
            bundled_firmware_version,
        )
        for client_id in [*records, *(cid for cid in runtime_clients if cid not in records)]
    ]
    rows.sort(key=lambda row: row["client_id"])
    return rows


def _ingest_client_row(
    client_id: str,
    record: ClientRecord | None,
    runtime: ClientIngestRuntimeSnapshot | None,
    bundled_firmware_version: str,
) -> HealthIngestClientResponse:
    """A sensor's ingest health; a fresh record's zeros and unknowns for what is not known."""
    if record is None:
        record = ClientRecord(client_id=client_id, name="")
    if runtime is None:
        runtime = ClientIngestRuntimeSnapshot()
    timing = record.timing_guard
    return {
        "client_id": client_id,
        "firmware_version": record.firmware_version,
        "firmware_status": firmware_status(record.firmware_version, bundled_firmware_version),
        "advertised_sample_rate_hz": record.sample_rate_hz,
        "estimated_ingest_hz": runtime.estimated_ingest_hz,
        "processed_packets": runtime.processed_packets,
        "processed_samples": runtime.processed_samples,
        "late_packets": runtime.late_packets,
        "last_packet_queue_age_ms": runtime.last_packet_queue_age_ms,
        "last_ack_latency_ms": runtime.last_ack_latency_ms,
        "frames_dropped": record.frames_dropped,
        "expected_frames_dropped": record.expected_frames_dropped,
        "last_expected_loss_reason": record.last_expected_loss_reason,
        "queue_overflow_drops": record.queue_overflow_drops,
        "server_queue_drops": record.server_queue_drops,
        "parse_errors": record.parse_errors,
        "duplicates_received": record.duplicates_received,
        "timing_state": timing.state,
        "timing_min_lag_ms": None if timing.min_lag_us is None else timing.min_lag_us / 1000.0,
        "effective_sample_rate_hz": timing.effective_rate_hz,
    }
