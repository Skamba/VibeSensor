"""Build the persisted settings services around one shared coordinator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from vibesensor.settings.car_settings import CarSettingsService
from vibesensor.settings.sensor_settings import SensorSettingsService
from vibesensor.settings.settings_persistence import SettingsPersistenceCoordinator
from vibesensor.settings.speed_source_settings import SpeedSourceSettingsService
from vibesensor.settings.ui_preferences import UiPreferencesService

if TYPE_CHECKING:
    from vibesensor.settings.settings_store import SettingsSnapshotStore
    from vibesensor.speed.source_coordinator import SpeedSourceService

__all__ = ["SettingsServices", "build_settings_services"]


@dataclass(slots=True)
class SettingsServices:
    """The settings services; all share the coordinator's lock and rollback."""

    coordinator: SettingsPersistenceCoordinator
    car_settings: CarSettingsService
    sensor_settings: SensorSettingsService
    speed_source_settings: SpeedSourceSettingsService
    ui_preferences: UiPreferencesService


def build_settings_services(
    store: SettingsSnapshotStore | None = None,
    speed_control: SpeedSourceService | None = None,
) -> SettingsServices:
    """Load the persisted settings snapshot from *store* and build every settings service."""
    coordinator = SettingsPersistenceCoordinator(store=store)
    car_settings = CarSettingsService(coordinator)
    return SettingsServices(
        coordinator=coordinator,
        car_settings=car_settings,
        sensor_settings=SensorSettingsService(coordinator),
        speed_source_settings=SpeedSourceSettingsService(coordinator, speed_control),
        ui_preferences=UiPreferencesService(coordinator),
    )
