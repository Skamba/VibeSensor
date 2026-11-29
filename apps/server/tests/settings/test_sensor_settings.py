"""Cover sensor settings service location assignment, defaults, and rollback behavior."""

from __future__ import annotations

import sqlite3

import pytest

from vibesensor.common.exceptions import PersistenceError
from vibesensor.history.history_db import HistoryDB
from vibesensor.settings.sensor_settings import SensorSettingsService
from vibesensor.settings.services import build_settings_services
from vibesensor.settings.settings_store import SettingsSnapshotStore


def _sensor_settings_service() -> SensorSettingsService:
    return build_settings_services().sensor_settings


def test_assign_sensor_location_sets_and_gets_sensor() -> None:
    settings = _sensor_settings_service()

    settings.assign_sensor_location("aa:bb:cc:dd:ee:ff", "front_left_wheel")

    sensors = settings.get_sensors()
    assert "aabbccddeeff" in sensors
    assert sensors["aabbccddeeff"]["name"] == "Front Left Wheel"
    assert sensors["aabbccddeeff"]["location_code"] == "front_left_wheel"


def test_assign_sensor_location_rejects_duplicate_location() -> None:
    settings = _sensor_settings_service()
    settings.assign_sensor_location("aa:bb:cc:dd:ee:ff", "front_left_wheel")

    with pytest.raises(ValueError, match="already assigned"):
        settings.assign_sensor_location("11:22:33:44:55:66", "front_left_wheel")


def test_assign_sensor_location_rejects_unknown_location_code() -> None:
    settings = _sensor_settings_service()

    with pytest.raises(ValueError, match="Unknown location_code"):
        settings.assign_sensor_location("aa:bb:cc:dd:ee:ff", "not_a_real_location")


def test_assign_sensor_location_can_clear_back_to_sensor_defaults() -> None:
    settings = _sensor_settings_service()
    settings.assign_sensor_location("aa:bb:cc:dd:ee:ff", "front_left_wheel")
    settings.assign_sensor_location("aa:bb:cc:dd:ee:ff", "")

    assert settings.get_sensors()["aabbccddeeff"] == {
        "name": "aabbccddeeff",
        "location_code": "",
    }


def test_assign_sensor_location_rolls_back_new_sensor_on_persist_error(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = HistoryDB(tmp_path / "history.db")
    settings = build_settings_services(store=db.settings_store()).sensor_settings

    def disk_full(_store: SettingsSnapshotStore, _payload: object) -> None:
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(SettingsSnapshotStore, "save", disk_full)
    with pytest.raises(PersistenceError, match="Failed to persist settings"):
        settings.assign_sensor_location("aa:bb:cc:dd:ee:ff", "front_left_wheel")

    assert settings.get_sensors() == {}
    db.close()


def test_sensor_settings_round_trip_through_shared_snapshot(tmp_path) -> None:
    db = HistoryDB(tmp_path / "history.db")
    services = build_settings_services(store=db.settings_store())

    services.sensor_settings.assign_sensor_location("aa:bb:cc:dd:ee:ff", "front_left_wheel")

    reloaded = build_settings_services(store=db.settings_store())
    sensors = reloaded.sensor_settings.get_sensors()
    assert "aabbccddeeff" in sensors
    assert sensors["aabbccddeeff"] == {
        "name": "Front Left Wheel",
        "location_code": "front_left_wheel",
    }
