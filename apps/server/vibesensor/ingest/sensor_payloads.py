"""Sensor API/WS payload projection helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from vibesensor.domain.sensor_firmware import FirmwareStatus, firmware_status
from vibesensor.ingest.protocol_messages import sensor_id_mac
from vibesensor.ingest.registry import SensorSnapshot
from vibesensor.ingest.sensor_metadata import default_sensor_name
from vibesensor.settings.sensor_metadata import resolve_sensor_presentation

if TYPE_CHECKING:
    from vibesensor.ingest.registry import SensorRegistry
    from vibesensor.settings.sensor_settings import SensorSettingsService

__all__ = [
    "SensorApiRow",
    "snapshot_for_api",
]


class SensorApiRow(TypedDict, total=True):
    id: str
    mac_address: str
    name: str
    connected: bool
    location_code: str
    firmware_version: str
    firmware_status: FirmwareStatus
    """The reported firmware against the firmware this Pi would flash."""
    sample_rate_hz: int
    last_seen_age_ms: int | None
    frames_total: int
    dropped_frames: int
    """Frames lost since the sensor was first seen (diagnostics; never resets)."""
    frame_loss_recent: bool
    """The sensor lost a significant share of its frames in the last minute."""
    frame_samples: int


def snapshot_for_api(
    registry: SensorRegistry,
    *,
    bundled_firmware_version: str = "",
    now_mono: float | None = None,
    sensor_metadata_reader: SensorSettingsService | None = None,
) -> list[SensorApiRow]:
    """The sensor rows of the API and WebSocket payloads, ordered by sensor id.

    Besides the sensors the registry holds, a sensor with a stored location that
    the registry no longer holds (offline since before the server started, or
    evicted) is listed as disconnected. The stored settings own each sensor's name
    and location; ``bundled_firmware_version`` is the firmware the Pi would flash
    ("" when unknown).
    """

    sensors_by_mac = sensor_metadata_reader.get_sensors() if sensor_metadata_reader else {}
    snapshots = registry.sensor_snapshots(now_mono=now_mono)
    held = {snapshot.sensor_id for snapshot in snapshots}
    snapshots.extend(
        SensorSnapshot(
            sensor_id=sensor_id,
            name=default_sensor_name(sensor_id),
            connected=False,
        )
        for sensor_id, sensor in sensors_by_mac.items()
        if sensor.location_code and sensor_id not in held
    )
    snapshots.sort(key=lambda snapshot: snapshot.sensor_id)
    rows: list[SensorApiRow] = []
    for snapshot in snapshots:
        name, location_code = resolve_sensor_presentation(
            sensor_id=snapshot.sensor_id,
            sensors_by_mac=sensors_by_mac,
            fallback_name=snapshot.name,
        )
        rows.append(
            {
                "id": snapshot.sensor_id,
                "mac_address": sensor_id_mac(snapshot.sensor_id),
                "name": name,
                "connected": snapshot.connected,
                "location_code": location_code,
                "firmware_version": snapshot.firmware_version,
                "firmware_status": firmware_status(
                    snapshot.firmware_version, bundled_firmware_version
                ),
                "sample_rate_hz": snapshot.sample_rate_hz,
                "last_seen_age_ms": snapshot.last_seen_age_ms,
                "frames_total": snapshot.frames_total,
                "dropped_frames": snapshot.dropped_frames,
                "frame_loss_recent": snapshot.frame_loss_recent,
                "frame_samples": snapshot.frame_samples,
            }
        )
    return rows
