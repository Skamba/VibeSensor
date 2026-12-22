"""Persisted speed-source settings, applied to the live speed source."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from vibesensor.speed.speed_source_config import (
    SpeedSourceConfig,
    SpeedSourcePayload,
    SpeedSourceUpdatePayload,
)

if TYPE_CHECKING:
    from vibesensor.settings.settings_persistence import SettingsPersistence
    from vibesensor.speed.source_coordinator import SpeedSourceService

__all__ = ["SpeedSourceSettingsService"]


class SpeedSourceSettingsService:
    """Persist the speed-source configuration and push it into the live speed source."""

    __slots__ = ("_settings", "_speed_control")

    def __init__(
        self,
        settings: SettingsPersistence,
        speed_control: SpeedSourceService | None = None,
    ) -> None:
        self._settings = settings
        self._speed_control = speed_control

    def speed_source_config(self) -> SpeedSourceConfig:
        return self._settings.state.speed_source.copy()

    def get_speed_source(self) -> SpeedSourcePayload:
        return self._settings.state.speed_source.to_dict()

    def update_speed_source(self, data: SpeedSourceUpdatePayload) -> SpeedSourcePayload:
        # One lock from reading the stored config to the live push: two updates
        # (an adapter pairing, a timeout edit) neither drop each other's change
        # nor reach the live speed source in another order than they were saved.
        with self._settings.lock:
            state = self._settings.state
            config = state.speed_source.updated(data)
            payload = config.to_dict()
            self._settings.commit(
                replace(state, speed_source=config),
                action="persist_speed_source",
                before=state.speed_source.to_dict(),
                after=payload,
            )
            self.sync_all()
        return payload

    def sync_all(self) -> None:
        """Push the stored config into the live speed source (none in settings-only tests)."""
        if self._speed_control is None:
            return
        with self._settings.lock:
            config = self._settings.state.speed_source
            self._speed_control.apply_speed_source_settings(
                effective_speed_kmh=config.manual_speed_kph,
                manual_source_selected=config.manual_source_selected,
                stale_timeout_s=config.stale_timeout_s,
                selected_source=config.speed_source,
                obd_device_mac=config.obd_device_mac,
                obd_device_name=config.obd_device_name,
            )
