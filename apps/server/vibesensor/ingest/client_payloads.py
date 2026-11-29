"""Client API/WS payload projection helpers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, TypedDict

from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.domain.sensor_firmware import FirmwareStatus, firmware_status
from vibesensor.ingest.client_metadata import default_client_name
from vibesensor.ingest.registry import ClientSnapshot
from vibesensor.settings.sensor_config import SensorConfigPayload
from vibesensor.settings.sensor_metadata import resolve_sensor_presentation

if TYPE_CHECKING:
    from vibesensor.ingest.registry import ClientRegistry
    from vibesensor.settings.sensor_settings import SensorSettingsService

__all__ = [
    "ClientApiRow",
    "build_client_api_row",
    "snapshot_for_api",
]


class ClientApiRow(TypedDict, total=True):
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


def build_client_api_row(
    snapshot: ClientSnapshot,
    *,
    bundled_firmware_version: str = "",
    sensors_by_mac: Mapping[str, SensorConfigPayload] | None = None,
) -> ClientApiRow:
    """Build a single client row for HTTP and WebSocket payloads.

    ``bundled_firmware_version`` is the firmware the Pi would flash ("" when unknown).
    ``sensors_by_mac`` is the stored sensor settings, which own each sensor's
    assigned name and location.
    """

    normalized_client_id = normalize_sensor_id(snapshot.client_id)
    name, location_code = resolve_sensor_presentation(
        sensor_id=snapshot.client_id,
        sensors_by_mac=sensors_by_mac or {},
        fallback_name=snapshot.name,
    )
    row: ClientApiRow = {
        "id": normalized_client_id,
        "mac_address": ":".join(
            normalized_client_id[idx : idx + 2] for idx in range(0, len(normalized_client_id), 2)
        ),
        "name": name,
        "connected": snapshot.connected,
        "location_code": location_code,
        "firmware_version": snapshot.firmware_version,
        "firmware_status": firmware_status(snapshot.firmware_version, bundled_firmware_version),
        "sample_rate_hz": snapshot.sample_rate_hz,
        "last_seen_age_ms": snapshot.last_seen_age_ms,
        "frames_total": snapshot.frames_total,
        "dropped_frames": snapshot.dropped_frames,
        "frame_loss_recent": snapshot.frame_loss_recent,
        "frame_samples": snapshot.frame_samples,
    }
    return row


def snapshot_for_api(
    registry: ClientRegistry,
    now: float | None = None,
    *,
    bundled_firmware_version: str = "",
    now_mono: float | None = None,
    sensor_metadata_reader: SensorSettingsService | None = None,
) -> list[ClientApiRow]:
    """The client rows of the API and WebSocket payloads, ordered by sensor id.

    Besides the sensors the registry holds, a sensor with a stored location that
    the registry no longer holds (offline since before the server started, or
    evicted) is listed as disconnected.
    """

    sensors_by_mac = sensor_metadata_reader.get_sensors() if sensor_metadata_reader else {}
    snapshots = registry.client_snapshots(now=now, now_mono=now_mono)
    held = {normalize_sensor_id(snapshot.client_id) for snapshot in snapshots}
    snapshots.extend(
        ClientSnapshot(
            client_id=sensor_id,
            name=default_client_name(sensor_id),
            connected=False,
        )
        for sensor_id, sensor in sensors_by_mac.items()
        if sensor["location_code"] and sensor_id not in held
    )
    snapshots.sort(key=lambda snapshot: snapshot.client_id)
    return [
        build_client_api_row(
            snapshot,
            bundled_firmware_version=bundled_firmware_version,
            sensors_by_mac=sensors_by_mac,
        )
        for snapshot in snapshots
    ]
