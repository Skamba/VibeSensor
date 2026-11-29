"""Helpers for stable per-run sensor metadata snapshots."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.recording.run_schema import RunSensorMetadata
from vibesensor.settings.sensor_config import SensorConfigPayload
from vibesensor.settings.sensor_metadata import resolve_sensor_presentation

if TYPE_CHECKING:
    from vibesensor.ingest.registry import SensorRegistry
    from vibesensor.settings.sensor_settings import SensorSettingsService

    pass


def build_run_sensor_snapshot(
    *,
    sensor_id: str,
    fallback_name: str,
    fallback_location_code: str,
    sample_rate_hz: int | None,
    firmware_version: str | None,
    sensors_by_mac: Mapping[str, SensorConfigPayload],
) -> RunSensorMetadata:
    """Build one stable run-scoped sensor snapshot from live metadata inputs."""

    display_name, location_code = resolve_sensor_presentation(
        sensor_id=sensor_id,
        sensors_by_mac=sensors_by_mac,
        fallback_name=fallback_name,
        fallback_location_code=fallback_location_code,
    )
    mount_orientation = _mount_orientation_or_none(
        sensor_id=sensor_id,
        sensors_by_mac=sensors_by_mac,
    )
    return RunSensorMetadata(
        sensor_id=sensor_id,
        display_name=display_name,
        location_code=location_code,
        mount_orientation=mount_orientation,
        sample_rate_hz=sample_rate_hz,
        firmware_version=firmware_version,
    )


def capture_run_sensor_snapshots(
    *,
    sensor_ids: Iterable[str],
    registry: SensorRegistry,
    sensor_metadata_reader: SensorSettingsService | None,
) -> dict[str, RunSensorMetadata]:
    """Capture deterministic run-start snapshots for the supplied sensor ids."""

    sensors_by_mac = sensor_metadata_reader.get_sensors() if sensor_metadata_reader else {}
    snapshots: dict[str, RunSensorMetadata] = {}
    normalized_sensor_ids = {
        str(sensor_id).strip() for sensor_id in sensor_ids if str(sensor_id).strip()
    }
    for sensor_id in sorted(normalized_sensor_ids):
        record = registry.get(sensor_id)
        if record is None:
            continue
        snapshots[sensor_id] = build_run_sensor_snapshot(
            sensor_id=record.sensor_id or sensor_id,
            fallback_name=record.name,
            fallback_location_code=record.location_code,
            sample_rate_hz=record.sample_rate_hz if record.sample_rate_hz > 0 else None,
            firmware_version=record.firmware_version.strip() or None,
            sensors_by_mac=sensors_by_mac,
        )
    return snapshots


def _mount_orientation_or_none(
    *,
    sensor_id: str,
    sensors_by_mac: Mapping[str, SensorConfigPayload],
) -> str | None:
    try:
        normalized_sensor_id = normalize_sensor_id(sensor_id)
    except ValueError:
        return None
    sensor = sensors_by_mac.get(normalized_sensor_id)
    if sensor is None:
        return None
    text = str(sensor.get("mount_orientation") or "").strip()
    return text or None
