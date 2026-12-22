"""Boundary observation gathering for live capture-readiness evaluation."""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from vibesensor.domain.capture_readiness import CaptureReadinessPolicy
from vibesensor.domain.run_context import RunContextSnapshot
from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.settings.sensor_config import SensorConfigPayload
from vibesensor.settings.sensor_metadata import resolve_sensor_presentation

if TYPE_CHECKING:
    from vibesensor.ingest.registry import SensorRecord, SensorRegistry
    from vibesensor.settings.sensor_settings import SensorSettingsService
    from vibesensor.speed.source_coordinator import SpeedSourceService

__all__ = [
    "CaptureReadinessObservation",
    "CaptureReadinessObdObservation",
    "CaptureReadinessSensorObservation",
    "CaptureReadinessSpeedObservation",
    "observe_capture_readiness",
]


@dataclass(frozen=True, slots=True)
class CaptureReadinessSensorObservation:
    sensor_id: str
    location_code: str
    frames_dropped: int
    queue_overflow_drops: int
    server_queue_drops: int
    parse_errors: int
    timing_degraded: bool = False
    frames_received: int = 0


@dataclass(frozen=True, slots=True)
class CaptureReadinessSpeedObservation:
    source: str
    speed_kmh: float | None
    age_s: float | None
    fallback_active: bool
    live_source_selected: bool
    """The user picked GPS or OBD-II and that source is enabled, so a missing
    speed means the source is not delivering yet rather than not chosen."""

    def fresh_live_kmh(self, policy: CaptureReadinessPolicy) -> float | None:
        """The speed, when a live source (not a typed-in or fallback speed) read it just now."""
        if (
            self.source not in policy.live_speed_sources
            or self.fallback_active
            or self.age_s is None
            or self.age_s > policy.max_speed_age_s
        ):
            return None
        return self.speed_kmh


@dataclass(frozen=True, slots=True)
class CaptureReadinessObdObservation:
    rpm: float | None
    rpm_age_s: float | None


@dataclass(frozen=True, slots=True)
class CaptureReadinessObservation:
    observed_at_mono_s: float
    active_sensors: tuple[CaptureReadinessSensorObservation, ...]
    run_context: RunContextSnapshot
    speed: CaptureReadinessSpeedObservation
    obd: CaptureReadinessObdObservation


def observe_capture_readiness(
    *,
    registry: SensorRegistry,
    run_context: RunContextSnapshot,
    speed_provider: SpeedSourceService,
    sensor_metadata_reader: SensorSettingsService | None = None,
    now_mono: float | None = None,
) -> CaptureReadinessObservation:
    observed_at_mono_s = time.monotonic() if now_mono is None else now_mono
    sensors_by_mac = sensor_metadata_reader.get_sensors() if sensor_metadata_reader else {}
    active_sensors = _active_sensors(registry, sensors_by_mac=sensors_by_mac)
    return CaptureReadinessObservation(
        observed_at_mono_s=observed_at_mono_s,
        active_sensors=active_sensors,
        run_context=run_context,
        speed=_speed_observation(speed_provider),
        obd=_obd_observation(speed_provider),
    )


def _active_sensors(
    registry: SensorRegistry,
    *,
    sensors_by_mac: Mapping[str, SensorConfigPayload],
) -> tuple[CaptureReadinessSensorObservation, ...]:
    active_sensors: list[CaptureReadinessSensorObservation] = []
    for sensor_id in registry.active_sensor_ids():
        sensor = registry.get(sensor_id)
        if sensor is not None:
            active_sensors.append(_sensor_observation(sensor, sensors_by_mac=sensors_by_mac))
    return tuple(active_sensors)


def _sensor_observation(
    sensor: SensorRecord,
    *,
    sensors_by_mac: Mapping[str, SensorConfigPayload],
) -> CaptureReadinessSensorObservation:
    _, location_code = resolve_sensor_presentation(
        sensor_id=sensor.sensor_id,
        sensors_by_mac=sensors_by_mac,
        fallback_name=sensor.name,
    )
    return CaptureReadinessSensorObservation(
        sensor_id=sensor.sensor_id,
        location_code=location_code,
        # Loss from an expected interruption (a Bluetooth scan, the sensor's
        # first seconds after a server restart) is no reason to wait.
        frames_dropped=sensor.frames_dropped - sensor.expected_frames_dropped,
        queue_overflow_drops=sensor.queue_overflow_drops - sensor.expected_queue_overflow_drops,
        server_queue_drops=sensor.server_queue_drops,
        parse_errors=sensor.parse_errors,
        timing_degraded=sensor.timing_guard.degraded,
        frames_received=sensor.frames_total,
    )


def _speed_observation(
    speed_provider: SpeedSourceService,
) -> CaptureReadinessSpeedObservation:
    speed_status = speed_provider.status_snapshot()
    selected_source = speed_provider.selected_source
    return CaptureReadinessSpeedObservation(
        source=str(speed_status.speed_source),
        speed_kmh=_finite_or_none(speed_status.effective_speed_kmh),
        age_s=speed_status.last_update_age_s,
        fallback_active=speed_status.fallback_active,
        live_source_selected=selected_source is SpeedSourceKind.OBD2
        or (selected_source is SpeedSourceKind.GPS and speed_status.gps_enabled),
    )


def _obd_observation(
    speed_provider: SpeedSourceService,
) -> CaptureReadinessObdObservation:
    obd_status = speed_provider.obd_status()
    return CaptureReadinessObdObservation(
        rpm=_finite_or_none(obd_status.last_rpm),
        rpm_age_s=obd_status.rpm_sample_age_s,
    )


def _finite_or_none(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None
