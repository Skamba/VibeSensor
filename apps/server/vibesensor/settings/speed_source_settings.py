"""Persisted speed-source settings, applied to the live speed source."""

from __future__ import annotations

from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Unpack

from vibesensor.speed.speed_source_config import SpeedSourceChanges, SpeedSourceConfig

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
        return self._settings.state.speed_source

    def update_speed_source(self, **changes: Unpack[SpeedSourceChanges]) -> SpeedSourceConfig:
        # One lock from reading the stored config to the live push: two updates
        # (an adapter pairing, a timeout edit) neither drop each other's change
        # nor reach the live speed source in another order than they were saved.
        with self._settings.lock:
            state = self._settings.state
            config = state.speed_source.updated(**changes)
            self._settings.commit(
                replace(state, speed_source=config),
                action="persist_speed_source",
                before=asdict(state.speed_source),
                after=asdict(config),
            )
            self.sync_all()
        return config

    def sync_all(self) -> None:
        """Push the stored config into the live speed source (none in settings-only tests)."""
        if self._speed_control is None:
            return
        with self._settings.lock:
            self._speed_control.apply_settings(self._settings.state.speed_source)
