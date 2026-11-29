"""Join a sensor's stored name and location with its runtime name."""

from __future__ import annotations

from collections.abc import Mapping

from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.settings.sensor_config import SensorConfigPayload

__all__ = ["resolve_sensor_presentation"]


def resolve_sensor_presentation(
    *,
    sensor_id: str,
    sensors_by_mac: Mapping[str, SensorConfigPayload],
    fallback_name: str,
) -> tuple[str, str]:
    """Return the display name and location code of *sensor_id*.

    The sensor settings own both. A sensor with no stored location has none
    (``""``). A sensor with no stored name, or whose stored name is only its
    identifier (the placeholder), shows *fallback_name*: the runtime name it
    advertises.
    """

    try:
        normalized_sensor_id = normalize_sensor_id(sensor_id)
    except ValueError:
        return fallback_name, ""
    sensor = sensors_by_mac.get(normalized_sensor_id)
    if sensor is None:
        return fallback_name, ""

    raw_name = str(sensor.get("name") or "").strip()
    resolved_name = fallback_name if not raw_name or raw_name == normalized_sensor_id else raw_name
    return resolved_name, str(sensor.get("location_code") or "").strip()
