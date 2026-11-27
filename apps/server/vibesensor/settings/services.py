"""Build the persisted settings services around one shared coordinator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from vibesensor.settings.car_settings import CarSettingsService
from vibesensor.settings.sensor_settings import SensorSettingsService
from vibesensor.settings.settings_persistence import SettingsPersistenceCoordinator
from vibesensor.settings.speed_source_runtime import (
    SpeedSourceRuntimeApplier,
    SpeedSourceSettingsService,
)
from vibesensor.settings.speed_source_settings import PersistedSpeedSourceSettingsService
from vibesensor.settings.ui_preferences import UiPreferencesService

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB
    from vibesensor.speed.source_coordinator import SpeedSourceControlService

__all__ = ["SettingsServices", "build_settings_services"]


@dataclass(slots=True)
class SettingsServices:
    """The settings services; all share the coordinator's lock and rollback."""

    coordinator: SettingsPersistenceCoordinator
    car_settings: CarSettingsService
    sensor_settings: SensorSettingsService
    speed_source_settings: PersistedSpeedSourceSettingsService
    ui_preferences: UiPreferencesService
    speed_source_service: SpeedSourceSettingsService


def build_settings_services(
    db: HistoryDB | None = None,
    speed_control: SpeedSourceControlService | None = None,
) -> SettingsServices:
    """Load the persisted settings snapshot from *db* and build every settings service."""
    coordinator = SettingsPersistenceCoordinator(db=db)
    car_settings = CarSettingsService(coordinator)
    speed_source_settings = PersistedSpeedSourceSettingsService(coordinator)
    return SettingsServices(
        coordinator=coordinator,
        car_settings=car_settings,
        sensor_settings=SensorSettingsService(coordinator),
        speed_source_settings=speed_source_settings,
        ui_preferences=UiPreferencesService(coordinator),
        speed_source_service=SpeedSourceSettingsService(
            settings_store=speed_source_settings,
            runtime_applier=SpeedSourceRuntimeApplier(speed_control=speed_control),
        ),
    )
