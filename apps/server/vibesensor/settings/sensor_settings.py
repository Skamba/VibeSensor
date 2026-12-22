"""The one owner of each sensor's assigned name and location."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

import msgspec

from vibesensor.domain.locations import label_for_code
from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.settings.sensor_config import SensorConfig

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

    def get_sensors(self) -> Mapping[str, SensorConfig]:
        """The stored sensors by normalized sensor id."""
        return self._settings.state.sensors

    def release_sensor_location(self, sensor_id: str) -> bool:
        """Clear the location of *sensor_id*; ``False`` when it had none."""
        sensor_id = normalize_sensor_id(sensor_id)
        with self._settings.lock:
            stored = self._settings.state.sensors.get(sensor_id)
            if stored is None or not stored.location_code:
                return False
            self.assign_sensor_location(sensor_id, "")
            return True

    def assign_sensor_location(self, sensor_id: str, location_code: str) -> None:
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
            for other_id, other in state.sensors.items():
                if location_code and other.location_code == location_code and other_id != sensor_id:
                    raise LocationConflictError(
                        f"Location '{location_code}' already assigned to {other.name}"
                    )
            stored = state.sensors.get(sensor_id)
            updated = SensorConfig(name=name, location_code=location_code)
            self._settings.commit(
                replace(state, sensors={**state.sensors, sensor_id: updated}),
                action="assign_sensor_location",
                before=msgspec.to_builtins(stored),
                after=msgspec.to_builtins(updated),
                sensor_id=sensor_id,
            )
