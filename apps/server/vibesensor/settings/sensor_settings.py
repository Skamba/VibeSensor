"""The one owner of each sensor's assigned name and location."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from vibesensor.domain.locations import label_for_code
from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.settings.sensor_config import SensorConfig, SensorsByMacPayload

if TYPE_CHECKING:
    from vibesensor.settings.settings_persistence import SettingsPersistence

__all__ = ["LocationConflictError", "SensorSettingsService", "UnknownLocationError"]


class UnknownLocationError(ValueError):
    """The location code is not one a sensor can be assigned to."""


class LocationConflictError(ValueError):
    """The location is already assigned to another sensor."""


class SensorSettingsService:
    """Read and assign the sensors' names and locations."""

    __slots__ = ("_settings",)

    def __init__(self, settings: SettingsPersistence) -> None:
        self._settings = settings

    def get_sensors(self) -> SensorsByMacPayload:
        return {
            sensor_id: sensor.to_dict()
            for sensor_id, sensor in self._settings.state.sensors.items()
        }

    def release_sensor_location(self, sensor_id: str) -> bool:
        """Clear the location of *sensor_id*; ``False`` when it had none."""
        with self._settings.lock:
            stored = self._settings.state.sensors.get(normalize_sensor_id(sensor_id))
            if stored is None or not stored.location_code:
                return False
            self.assign_sensor_location(stored.sensor_id, "")
            return True

    def assign_sensor_location(self, sensor_id: str, location_code: str) -> SensorsByMacPayload:
        """Assign *location_code* (``""`` clears it) and name the sensor after it.

        Raises ``UnknownLocationError`` for a code that is no location and
        ``LocationConflictError`` when another sensor holds the location.
        """
        sensor_id = normalize_sensor_id(sensor_id)
        location_code = location_code.strip()
        name = label_for_code(location_code) if location_code else sensor_id
        if name is None:
            raise UnknownLocationError("Unknown location_code")

        with self._settings.lock:
            state = self._settings.state
            for other in state.sensors.values():
                if (
                    location_code
                    and other.location_code == location_code
                    and other.sensor_id != sensor_id
                ):
                    raise LocationConflictError(
                        f"Location '{location_code}' already assigned to {other.name}"
                    )
            stored = state.sensors.get(sensor_id)
            updated = replace(
                stored or SensorConfig(sensor_id=sensor_id, name="", location_code=""),
                name=name,
                location_code=location_code,
            )
            self._settings.commit(
                replace(state, sensors={**state.sensors, sensor_id: updated}),
                action="assign_sensor_location",
                before=stored.to_dict() if stored is not None else None,
                after=updated.to_dict(),
                sensor_id=sensor_id,
            )
        return {sensor_id: updated.to_dict()}
