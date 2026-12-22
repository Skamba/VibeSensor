"""The settings held in memory, and the one place that loads and saves them."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from threading import RLock
from typing import TYPE_CHECKING

from vibesensor.common.exceptions import PersistenceError
from vibesensor.common.structured_logging import log_extra
from vibesensor.domain.car import Car
from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.settings.car_config import (
    car_from_persistence_dict,
    car_to_persistence_dict,
    needs_library_fields,
)
from vibesensor.settings.sensor_config import SensorConfig
from vibesensor.settings.settings_store import SettingsSnapshot
from vibesensor.settings.settings_types import LanguageCode, SpeedUnitCode
from vibesensor.speed.speed_source_config import SpeedSourceConfig

if TYPE_CHECKING:
    from vibesensor.settings.settings_store import SettingsSnapshotStore

__all__ = ["SettingsPersistence", "SettingsState", "settings_snapshot"]

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SettingsState:
    """Every persisted setting. A change replaces the whole state."""

    cars: tuple[Car, ...] = ()
    active_car_id: str | None = None
    speed_source: SpeedSourceConfig = field(default_factory=SpeedSourceConfig)
    language: LanguageCode = "en"
    speed_unit: SpeedUnitCode = "kmh"
    time_zone: str | None = None
    """The user's IANA time zone, as reported by the browser; ``None`` until known."""
    sensors: Mapping[str, SensorConfig] = field(default_factory=dict)


class SettingsPersistence:
    """Hold the current ``SettingsState`` for the settings services and save every change.

    A service changes a setting under ``lock``: it reads ``state``, builds the
    new one and passes that to ``commit``.
    """

    __slots__ = ("_store", "lock", "state")

    def __init__(self, store: SettingsSnapshotStore | None = None) -> None:
        self.lock = RLock()
        self._store = store
        snapshot = store.load() if store is not None else None
        self.state = SettingsState() if snapshot is None else _state_from_snapshot(snapshot)
        cars = _with_library_fields(self.state.cars)
        if cars != self.state.cars:
            self.state = replace(self.state, cars=cars)
            try:
                self._save(self.state)
            except PersistenceError:
                LOGGER.warning("Drive layouts filled in from the car library were not saved")

    def commit(
        self, state: SettingsState, *, action: str, before: object, after: object, **fields: object
    ) -> None:
        """Save *state* and make it the current one, then log *action* for the audit trail.

        The settings in memory change only after the save: when it fails, for
        whatever reason, they stay as they were and never differ from the disk.
        """
        with self.lock:
            self._save(state)
            self.state = state
        LOGGER.info(
            "settings_change",
            extra=log_extra(
                event="settings_change",
                settings_action=action,
                before=before,
                after=after,
                **fields,
            ),
        )

    def _save(self, state: SettingsState) -> None:
        if self._store is None:
            return
        try:
            self._store.save(settings_snapshot(state))
        except (sqlite3.Error, OSError) as exc:
            LOGGER.error("Failed to persist settings to SQLite", exc_info=True)
            raise PersistenceError("Failed to persist settings to SQLite") from exc


def settings_snapshot(state: SettingsState) -> SettingsSnapshot:
    """*state* in its stored form."""
    speed_source = state.speed_source
    return SettingsSnapshot(
        cars=[car_to_persistence_dict(car) for car in state.cars],
        activeCarId=state.active_car_id,
        speedSource=speed_source.speed_source,
        speedSourceChosen=speed_source.speed_source_chosen,
        manualSpeedKph=speed_source.manual_speed_kph,
        staleTimeoutS=speed_source.stale_timeout_s,
        obdDeviceMac=speed_source.obd_device_mac,
        obdDeviceName=speed_source.obd_device_name,
        language=state.language,
        speedUnit=state.speed_unit,
        timeZone=state.time_zone,
        sensorsByMac=dict(state.sensors),
    )


def _state_from_snapshot(snapshot: SettingsSnapshot) -> SettingsState:
    cars = tuple(car_from_persistence_dict(car) for car in snapshot.cars)
    return SettingsState(
        cars=cars,
        active_car_id=(
            snapshot.activeCarId if any(car.id == snapshot.activeCarId for car in cars) else None
        ),
        speed_source=_speed_source_from_snapshot(snapshot),
        language=snapshot.language,
        speed_unit=snapshot.speedUnit,
        time_zone=snapshot.timeZone,
        sensors=snapshot.sensorsByMac,
    )


def _speed_source_from_snapshot(snapshot: SettingsSnapshot) -> SpeedSourceConfig:
    chosen = snapshot.speedSourceChosen
    if chosen is None:
        # Older versions did not record the choice; only GPS, the default, could be unchosen.
        chosen = snapshot.speedSource is not SpeedSourceKind.GPS
    return SpeedSourceConfig(
        speed_source=snapshot.speedSource,
        speed_source_chosen=chosen,
        manual_speed_kph=snapshot.manualSpeedKph,
        stale_timeout_s=snapshot.staleTimeoutS,
        obd_device_mac=snapshot.obdDeviceMac,
        obd_device_name=snapshot.obdDeviceName,
    ).normalized()


def _with_library_fields(cars: tuple[Car, ...]) -> tuple[Car, ...]:
    """Fill the drive layout, powertrain and engine of cars saved before they existed.

    Only a car picked from the library (it has a variant) and missing one of
    them needs the library, so the library is loaded only then.
    """

    if not any(needs_library_fields(car) for car in cars):
        return cars
    from vibesensor.settings.car_library import with_library_fields

    return tuple(with_library_fields(car) for car in cars)
