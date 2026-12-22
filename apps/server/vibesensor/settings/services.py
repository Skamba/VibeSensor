"""Build the persisted settings services around one shared state."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from vibesensor.settings.car_settings import CarSettingsService
from vibesensor.settings.sensor_settings import SensorSettingsService
from vibesensor.settings.settings_persistence import SettingsPersistence
from vibesensor.settings.speed_source_settings import SpeedSourceSettingsService
from vibesensor.settings.ui_preferences import UiPreferencesService

if TYPE_CHECKING:
    from vibesensor.settings.settings_store import SettingsSnapshotStore
    from vibesensor.speed.source_coordinator import SpeedSourceService

__all__ = ["SettingsServices", "build_settings_services"]


@dataclass(slots=True)
class SettingsServices:
    """The settings services; all read and change the state in ``persistence``."""

    persistence: SettingsPersistence
    car_settings: CarSettingsService
    sensor_settings: SensorSettingsService
    speed_source_settings: SpeedSourceSettingsService
    ui_preferences: UiPreferencesService


def build_settings_services(
    store: SettingsSnapshotStore | None = None,
    speed_control: SpeedSourceService | None = None,
) -> SettingsServices:
    """Load the persisted settings from *store* and build every settings service."""
    persistence = SettingsPersistence(store)
    return SettingsServices(
        persistence=persistence,
        car_settings=CarSettingsService(persistence),
        sensor_settings=SensorSettingsService(persistence),
        speed_source_settings=SpeedSourceSettingsService(persistence, speed_control),
        ui_preferences=UiPreferencesService(persistence),
    )
