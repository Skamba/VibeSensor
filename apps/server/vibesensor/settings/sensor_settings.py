"""The one owner of each sensor's assigned name and location."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from vibesensor.domain.locations import label_for_code
from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.settings.car_settings import clamp_str
from vibesensor.settings.location_assignment_validator import (
    AssignedLocation,
    LocationAssignmentValidator,
    UnknownLocationError,
)
from vibesensor.settings.sensor_config import (
    SensorConfig,
    SensorsByMacPayload,
)
from vibesensor.settings.settings_transaction import log_settings_change

if TYPE_CHECKING:
    from vibesensor.settings.settings_persistence import SettingsPersistenceCoordinator

LOGGER = logging.getLogger(__name__)
_LOCATION_VALIDATOR = LocationAssignmentValidator()


@dataclass(slots=True)
class SensorSettingsState:
    """Mutable sensor-settings state shared by focused persisted settings services."""

    sensors: dict[str, SensorConfig] = field(default_factory=dict)


class SensorSettingsService:
    """Persisted sensor-metadata collaborator backed by the shared snapshot coordinator."""

    __slots__ = ("_lock", "_state", "_update_with_rollback")

    def __init__(self, persistence: SettingsPersistenceCoordinator) -> None:
        self._lock = persistence.lock
        self._state = persistence.sensor_state
        self._update_with_rollback = persistence.update_with_rollback

    def sensors_payload_unlocked(self) -> SensorsByMacPayload:
        return {sensor_id: cfg.to_dict() for sensor_id, cfg in self._state.sensors.items()}

    def sensor_configs_snapshot_unlocked(self) -> dict[str, SensorConfig]:
        return {
            sensor_id: SensorConfig.from_dict(sensor_id, cfg.to_dict())
            for sensor_id, cfg in self._state.sensors.items()
        }

    def get_sensors(self) -> SensorsByMacPayload:
        with self._lock:
            return self.sensors_payload_unlocked()

    def release_sensor_location(self, sensor_id: str) -> bool:
        """Clear the location of *sensor_id*; ``False`` when it had none."""
        normalized_sensor_id = normalize_sensor_id(sensor_id)
        with self._lock:
            stored = self._state.sensors.get(normalized_sensor_id)
            if stored is None or not stored.location_code:
                return False
            self.assign_sensor_location(normalized_sensor_id, "")
            return True

    def assign_sensor_location(self, sensor_id: str, location_code: str) -> SensorsByMacPayload:
        """Assign *location_code* (``""`` clears it) and name the sensor after it.

        Raises ``UnknownLocationError`` for a code that is no location and
        ``LocationConflictError`` when another sensor holds the location.
        """
        normalized_sensor_id = normalize_sensor_id(sensor_id)
        normalized_location = _LOCATION_VALIDATOR.normalize(location_code)
        if normalized_location:
            label = label_for_code(normalized_location)
            if label is None:
                raise UnknownLocationError("Unknown location_code")
            name = label
        else:
            name = normalized_sensor_id

        sensor_id = normalized_sensor_id

        def _apply(_previous: dict[str, SensorConfig]) -> bool:
            existing = self._state.sensors.get(sensor_id)
            if existing is None:
                updated = SensorConfig(sensor_id=sensor_id, name=sensor_id, location_code="")
            else:
                updated = SensorConfig.from_dict(sensor_id, existing.to_dict())
            updated.name = clamp_str(name, 64) or sensor_id
            _LOCATION_VALIDATOR.validate_assignment(
                owner_id=sensor_id,
                location_code=normalized_location,
                assigned_locations=(
                    AssignedLocation(
                        owner_id=other_id,
                        owner_name=other.name or other.sensor_id,
                        location_code=other.location_code,
                    )
                    for other_id, other in self._state.sensors.items()
                ),
            )
            updated.location_code = normalized_location
            self._state.sensors[sensor_id] = updated
            return True

        return self._update_with_rollback(
            snapshot=self.sensor_configs_snapshot_unlocked,
            apply=_apply,
            restore=lambda previous: setattr(self._state, "sensors", previous),
            audit_log=lambda previous: log_settings_change(
                LOGGER,
                action="assign_sensor_location",
                before=(
                    previous_sensor.to_dict()
                    if (previous_sensor := previous.get(sensor_id)) is not None
                    else None
                ),
                after=self._state.sensors[sensor_id].to_dict(),
                sensor_id=sensor_id,
            ),
            result=lambda: {sensor_id: self._state.sensors[sensor_id].to_dict()},
        )
