"""What a run stores about each of its sensors, fixed when the run first sees it."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.recording.run_schema import RunSensorMetadata
from vibesensor.settings.sensor_metadata import resolve_sensor_presentation

if TYPE_CHECKING:
    from vibesensor.ingest.registry import SensorRecord, SensorRegistry
    from vibesensor.settings.sensor_settings import SensorSettingsService


def build_run_sensor_snapshot(
    record: SensorRecord,
    *,
    sample_rate_hz: int | None,
    sensor_metadata_reader: SensorSettingsService | None,
) -> RunSensorMetadata:
    """Join what a sensor announced with its stored name, location and mounting."""
    sensors_by_mac = {} if sensor_metadata_reader is None else sensor_metadata_reader.get_sensors()
    display_name, location_code = resolve_sensor_presentation(
        sensor_id=record.sensor_id,
        sensors_by_mac=sensors_by_mac,
        fallback_name=record.name,
    )
    stored = sensors_by_mac.get(normalize_sensor_id(record.sensor_id))
    mount_orientation = stored.get("mount_orientation") if stored is not None else None
    return RunSensorMetadata(
        sensor_id=record.sensor_id,
        display_name=display_name,
        location_code=location_code,
        mount_orientation=str(mount_orientation or "").strip() or None,
        sample_rate_hz=sample_rate_hz,
        firmware_version=record.firmware_version.strip() or None,
    )


def capture_run_sensor_snapshots(
    *,
    sensor_ids: Iterable[str],
    registry: SensorRegistry,
    sensor_metadata_reader: SensorSettingsService | None,
) -> dict[str, RunSensorMetadata]:
    """The snapshots of the sensors connected when a run starts."""
    records = (registry.get(sensor_id) for sensor_id in sorted(sensor_ids))
    return {
        record.sensor_id: build_run_sensor_snapshot(
            record,
            sample_rate_hz=record.sample_rate_hz if record.sample_rate_hz > 0 else None,
            sensor_metadata_reader=sensor_metadata_reader,
        )
        for record in records
        if record is not None
    }
