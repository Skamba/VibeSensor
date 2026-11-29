"""Health-related HTTP API request/response models."""

from __future__ import annotations

from typing import Literal, TypedDict

from pydantic import ConfigDict, with_config

from vibesensor.common.root_side import RootSideState
from vibesensor.domain.sensor_firmware import FirmwareStatus
from vibesensor.ingest.registry import ExpectedFrameLoss
from vibesensor.ingest.sensor_timing import SensorTimingState
from vibesensor.live.payload_types import IntakeStatsPayload
from vibesensor.power.monitor import PowerSnapshot
from vibesensor.recording.status_reporting import RunRecorderHealthSnapshot


@with_config(ConfigDict(extra="forbid"))
class HealthDataLossResponse(TypedDict):
    """Response body for aggregated client data-loss counters."""

    tracked_clients: int
    affected_clients: int
    frames_dropped: int
    buffer_overflow_drops: int
    queue_overflow_drops: int
    server_queue_drops: int
    parse_errors: int


@with_config(ConfigDict(extra="forbid"))
class HealthRecentDataLossResponse(TypedDict):
    """Data loss in the last ``window_s`` seconds; health warnings use only these."""

    window_s: int
    frame_loss_clients: int
    """Clients that lost at least 1 % of their frames in the window."""
    frames_dropped: int
    expected_frames_dropped: int
    """Frames lost to an expected interruption (a sensor's first seconds after a
    server restart, a Bluetooth OBD scan or pairing); not in ``frames_dropped``
    and never a warning."""
    buffer_overflow_drops: int
    queue_overflow_drops: int
    server_queue_drops: int
    parse_errors: int


@with_config(ConfigDict(extra="forbid"))
class HealthUdpIngestResponse(TypedDict):
    queue_depth: int
    queue_max_depth: int
    enqueued_datagrams: int
    dropped_datagrams: int
    processed_datagrams: int
    last_packet_queue_age_ms: float
    max_packet_queue_age_ms: float
    last_ack_latency_ms: float
    max_ack_latency_ms: float


@with_config(ConfigDict(extra="forbid"))
class HealthRawCaptureResponse(TypedDict):
    queue_depth: int
    queue_max_depth: int
    dropped_chunks: int
    write_error_chunks: int
    pressure_state: Literal["ok", "warn", "degraded"]


@with_config(ConfigDict(extra="forbid"))
class HealthWsPublishResponse(TypedDict):
    active_connections: int
    total_publish_ticks: int
    last_publish_duration_ms: float
    max_publish_duration_ms: float


@with_config(ConfigDict(extra="forbid"))
class HealthIngestClientResponse(TypedDict):
    client_id: str
    firmware_version: str
    firmware_status: FirmwareStatus
    """The reported firmware against the firmware this Pi flashes."""
    advertised_sample_rate_hz: int
    estimated_ingest_hz: float
    processed_packets: int
    processed_samples: int
    late_packets: int
    last_packet_queue_age_ms: float
    last_ack_latency_ms: float
    frames_dropped: int
    expected_frames_dropped: int
    """The part of ``frames_dropped`` lost to an expected interruption."""
    last_expected_loss_reason: ExpectedFrameLoss | None
    queue_overflow_drops: int
    server_queue_drops: int
    parse_errors: int
    duplicates_received: int
    timing_state: SensorTimingState
    timing_min_lag_ms: float | None
    effective_sample_rate_hz: float | None


@with_config(ConfigDict(extra="forbid"))
class HealthIngestResponse(TypedDict):
    udp: HealthUdpIngestResponse
    raw_capture: HealthRawCaptureResponse
    ws_publish: HealthWsPublishResponse
    clients: list[HealthIngestClientResponse]


@with_config(ConfigDict(extra="forbid"))
class HealthSubsystemResponse(TypedDict):
    status: Literal["ready", "degraded", "unhealthy"]
    reason_codes: list[str]


@with_config(ConfigDict(extra="forbid"))
class HealthRootSideResponse(TypedDict):
    """Whether the installed root-side helpers and units match this release."""

    state: RootSideState
    """``outdated``: reinstall the root side from this release's tree
    (docs/operational-runbooks.md); ``not_installed``: no systemd install."""
    installed_digest: str | None
    expected_digest: str


@with_config(ConfigDict(extra="forbid"))
class HealthResponse(TypedDict):
    """Response body for the server health check endpoint."""

    status: Literal["ok", "warn", "degraded"]
    startup_state: str
    startup_phase: str
    startup_error: str | None
    startup_warnings: list[str]
    background_task_failures: dict[str, str]
    db_corruption_detected: bool
    history_db_quarantined: list[str]
    """Entries under ``history-db-backups/``: history databases set aside because
    a version could not open them (docs/operational-runbooks.md). Not part of
    ``status``."""
    processing_state: str
    processing_failures: int
    processing_failure_categories: dict[str, int]
    processing_last_failure: str | None
    sample_rate_mismatch_count: int
    frame_size_mismatch_count: int

    degradation_reasons: list[str]
    subsystems: dict[str, HealthSubsystemResponse]
    data_loss: HealthDataLossResponse
    recent_data_loss: HealthRecentDataLossResponse
    persistence: RunRecorderHealthSnapshot
    intake_stats: IntakeStatsPayload
    ingest: HealthIngestResponse
    root_side: HealthRootSideResponse
    power: PowerSnapshot

    tick_duration_s: float
    max_tick_duration_s: float
    tick_count: int
    db_last_write_duration_s: float
    db_max_write_duration_s: float
