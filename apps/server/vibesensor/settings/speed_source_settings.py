"""Persisted speed-source settings, applied to the live speed source."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from vibesensor.settings.settings_transaction import log_settings_change
from vibesensor.speed.speed_source_config import (
    SpeedSourceConfig,
    SpeedSourcePayload,
    SpeedSourceUpdatePayload,
)

if TYPE_CHECKING:
    from vibesensor.settings.settings_persistence import SettingsPersistenceCoordinator
    from vibesensor.speed.source_coordinator import SpeedSourceService

__all__ = ["SpeedSourceSettingsService", "SpeedSourceSettingsState"]

LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class SpeedSourceSettingsState:
    """Mutable speed-source settings shared by the focused persisted services."""

    config: SpeedSourceConfig = field(default_factory=SpeedSourceConfig.default)


class SpeedSourceSettingsService:
    """Persist the speed-source configuration and push it into the live speed source."""

    __slots__ = ("_lock", "_speed_control", "_state", "_update_with_rollback")

    def __init__(
        self,
        persistence: SettingsPersistenceCoordinator,
        speed_control: SpeedSourceService | None = None,
    ) -> None:
        self._lock = persistence.lock
        self._state = persistence.speed_source_state
        self._update_with_rollback = persistence.update_with_rollback
        self._speed_control = speed_control

    def speed_source_config(self) -> SpeedSourceConfig:
        with self._lock:
            return self._state.config.copy()

    def get_speed_source(self) -> SpeedSourcePayload:
        return self.speed_source_config().to_dict()

    def update_speed_source(self, data: SpeedSourceUpdatePayload) -> SpeedSourcePayload:
        # One lock from reading the stored config to the live push: two updates
        # (an adapter pairing, a timeout edit) neither drop each other's change
        # nor reach the live speed source in another order than they were saved.
        with self._lock:
            persisted = self._persist(data)
            self._apply(persisted)
        return persisted.to_dict()

    def sync_all(self) -> None:
        with self._lock:
            self._apply(self._state.config.copy())

    def _apply(self, config: SpeedSourceConfig) -> None:
        """Push *config* into the live speed source (none in settings-only tests)."""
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

    def _persist(self, data: SpeedSourceUpdatePayload) -> SpeedSourceConfig:
        next_config = SpeedSourceConfig.default()

        def _apply(_previous: SpeedSourcePayload) -> bool:
            nonlocal next_config
            # Built from the stored config under the settings lock.
            next_config = self._state.config.updated(data)
            self._state.config = next_config.copy()
            return True

        return self._update_with_rollback(
            snapshot=lambda: self._state.config.to_dict(),
            apply=_apply,
            restore=lambda previous: setattr(
                self._state,
                "config",
                SpeedSourceConfig.from_dict(previous),
            ),
            audit_log=lambda previous: log_settings_change(
                LOGGER,
                action="persist_speed_source",
                before=previous,
                after=next_config.to_dict(),
            ),
            result=self.speed_source_config,
        )
