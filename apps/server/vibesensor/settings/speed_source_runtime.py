"""Explicit runtime orchestration for persisted speed-source settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vibesensor.speed.speed_source_config import (
    SpeedSourceConfig,
    SpeedSourcePayload,
    SpeedSourceUpdatePayload,
)

if TYPE_CHECKING:
    from vibesensor.settings.speed_source_settings import PersistedSpeedSourceSettingsService
    from vibesensor.speed.source_coordinator import SpeedSourceControlService

__all__ = [
    "SpeedSourceSettingsService",
]


class SpeedSourceSettingsService:
    """Coordinate persisted speed-source updates with runtime application."""

    __slots__ = ("_settings_store", "_speed_control")

    def __init__(
        self,
        *,
        settings_store: PersistedSpeedSourceSettingsService,
        speed_control: SpeedSourceControlService | None,
    ) -> None:
        self._settings_store = settings_store
        self._speed_control = speed_control

    def get_speed_source(self) -> SpeedSourcePayload:
        return self._settings_store.get_speed_source()

    def update_speed_source(self, data: SpeedSourceUpdatePayload) -> SpeedSourcePayload:
        persisted = self._settings_store.persist_speed_source(
            self._settings_store.preview_speed_source_update(data),
        )
        self._apply(persisted)
        return persisted.to_dict()

    def sync_all(self) -> None:
        self._apply(self._settings_store.speed_source_config())

    def _apply(self, config: SpeedSourceConfig) -> None:
        """Push *config* into the long-lived speed monitors (none in settings-only tests)."""
        if self._speed_control is None:
            return
        self._speed_control.apply_speed_source_settings(
            effective_speed_kmh=config.manual_speed_kph,
            manual_source_selected=config.manual_source_selected,
            stale_timeout_s=config.stale_timeout_s,
            selected_source=config.speed_source,
            obd_device_mac=config.obd_device_mac,
            obd_device_name=config.obd_device_name,
        )
