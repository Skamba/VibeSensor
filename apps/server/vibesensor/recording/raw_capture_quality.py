"""Raw-capture loss policy used by history, reports, and post-analysis gating."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

from vibesensor.common.json_types import JsonObject
from vibesensor.recording.raw_capture import (
    RawCaptureLossStats,
    RawCaptureManifest,
    RawCaptureSensorManifest,
)

type RawCaptureLossPolicySeverity = Literal["ok", "warn", "degraded", "fatal"]

_DEGRADED_SENSOR_DROP_RATIO = 0.01
_FATAL_SENSOR_DROP_RATIO = 0.05
_DEGRADED_LOSS_EVENTS_PER_MINUTE = 3.0
_FATAL_LOSS_EVENTS_PER_MINUTE = 30.0
_DEGRADED_QUEUE_OVERFLOW_CHUNKS = 10
_FATAL_QUEUE_OVERFLOW_CHUNKS = 100
_MIN_LOSS_RATE_DURATION_S = 60.0


@dataclass(frozen=True, slots=True)
class RawCaptureLossPolicyAssessment:
    """How bad a run's raw-capture losses are; the defaults are a capture without any."""

    severity: RawCaptureLossPolicySeverity = "ok"
    reason: str = "raw_capture_loss_ok"
    affected_sensor_count: int = 0
    queue_overflow_sensor_count: int = 0
    total_chunk_count: int = 0
    total_loss_event_count: int = 0
    total_dropped_chunk_count: int = 0
    queue_overflow_chunk_count: int = 0
    max_sensor_drop_ratio: float = 0.0
    max_sensor_loss_events_per_minute: float = 0.0

    def to_json_object(self) -> JsonObject:
        return {
            **asdict(self),
            "max_sensor_drop_ratio": round(self.max_sensor_drop_ratio, 6),
            "max_sensor_loss_events_per_minute": round(self.max_sensor_loss_events_per_minute, 3),
        }


def assess_raw_capture_loss_policy(manifest: RawCaptureManifest) -> RawCaptureLossPolicyAssessment:
    """Classify raw-capture loss against stable per-sensor/run-duration thresholds."""
    sensors = {sensor.sensor_id: sensor for sensor in manifest.sensors}
    affected = [
        (row.losses, sensors.get(row.sensor_id))
        for row in manifest.sensor_losses
        if row.losses.total_loss_event_count > 0
    ]
    max_drop_ratio = max((_drop_ratio(*sensor) for sensor in affected), default=0.0)
    max_events_per_minute = max((_events_per_minute(*sensor) for sensor in affected), default=0.0)
    severity, reason = _classify_loss(
        manifest.losses,
        max_sensor_drop_ratio=max_drop_ratio,
        max_sensor_loss_events_per_minute=max_events_per_minute,
    )
    return RawCaptureLossPolicyAssessment(
        severity=severity,
        reason=reason,
        affected_sensor_count=len(affected),
        queue_overflow_sensor_count=sum(
            losses.queue_overflow_chunk_count > 0 for losses, _sensor in affected
        ),
        total_chunk_count=sum(sensor.chunk_count for sensor in manifest.sensors),
        total_loss_event_count=manifest.losses.total_loss_event_count,
        total_dropped_chunk_count=manifest.losses.total_dropped_chunk_count,
        queue_overflow_chunk_count=manifest.losses.queue_overflow_chunk_count,
        max_sensor_drop_ratio=max_drop_ratio,
        max_sensor_loss_events_per_minute=max_events_per_minute,
    )


def _classify_loss(
    losses: RawCaptureLossStats,
    *,
    max_sensor_drop_ratio: float,
    max_sensor_loss_events_per_minute: float,
) -> tuple[RawCaptureLossPolicySeverity, str]:
    if losses.total_loss_event_count == 0:
        return "ok", "raw_capture_loss_ok"
    if (
        max_sensor_drop_ratio >= _FATAL_SENSOR_DROP_RATIO
        or max_sensor_loss_events_per_minute >= _FATAL_LOSS_EVENTS_PER_MINUTE
        or losses.queue_overflow_chunk_count >= _FATAL_QUEUE_OVERFLOW_CHUNKS
    ):
        return "fatal", "raw_capture_queue_overflow_fatal"
    if (
        max_sensor_drop_ratio >= _DEGRADED_SENSOR_DROP_RATIO
        or max_sensor_loss_events_per_minute >= _DEGRADED_LOSS_EVENTS_PER_MINUTE
        or losses.queue_overflow_chunk_count >= _DEGRADED_QUEUE_OVERFLOW_CHUNKS
        or losses.write_error_chunk_count > 0
    ):
        return "degraded", "raw_capture_loss_degraded"
    return "warn", "raw_capture_loss_warn"


def _drop_ratio(losses: RawCaptureLossStats, sensor: RawCaptureSensorManifest | None) -> float:
    """The share of the sensor's chunks that were dropped; *sensor* is None if none were stored."""
    dropped = losses.total_dropped_chunk_count
    stored = sensor.chunk_count if sensor is not None else 0
    return dropped / (stored + dropped) if dropped else 0.0


def _events_per_minute(
    losses: RawCaptureLossStats, sensor: RawCaptureSensorManifest | None
) -> float:
    if sensor is None or sensor.sample_rate_hz <= 0:
        return 0.0
    duration_s = sensor.sample_count / sensor.sample_rate_hz
    if duration_s < _MIN_LOSS_RATE_DURATION_S:
        return 0.0
    return losses.total_loss_event_count / (duration_s / 60.0)
