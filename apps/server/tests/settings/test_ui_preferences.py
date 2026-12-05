"""Focused tests for persisted UI language, speed-unit and time-zone preferences."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_support.settings_services import write_raw_settings_snapshot

from vibesensor.history.history_db import HistoryDB
from vibesensor.settings.services import build_settings_services
from vibesensor.settings.settings_snapshot import SettingsSnapshotPayload


class _CountingStore:
    """A settings store that remembers the last snapshot and counts the writes."""

    def __init__(self) -> None:
        self.snapshot: SettingsSnapshotPayload | None = None
        self.saves = 0

    def load(self) -> SettingsSnapshotPayload | None:
        return self.snapshot

    def save(self, snapshot: SettingsSnapshotPayload) -> None:
        self.snapshot = snapshot
        self.saves += 1


def test_ui_preferences_language_roundtrip() -> None:
    services = build_settings_services()
    assert services.ui_preferences.language == "en"
    assert services.ui_preferences.set_language("nl") == "nl"
    assert services.ui_preferences.language == "nl"


def test_ui_preferences_speed_unit_roundtrip(tmp_path: Path) -> None:
    db = HistoryDB(tmp_path / "history.db")
    services = build_settings_services(store=db.settings_store())
    assert services.ui_preferences.speed_unit == "kmh"

    services.ui_preferences.set_speed_unit("mps")
    assert services.ui_preferences.speed_unit == "mps"

    reloaded = build_settings_services(store=db.settings_store())
    assert reloaded.ui_preferences.speed_unit == "mps"


def test_ui_preferences_load_legacy_language_and_speed_unit_defaults(tmp_path: Path) -> None:
    db = HistoryDB(tmp_path / "history.db")
    write_raw_settings_snapshot(db, '{"language": " NL ", "speedUnit": " MPS "}')
    services = build_settings_services(store=db.settings_store())
    assert services.ui_preferences.language == "en"
    assert services.ui_preferences.speed_unit == "kmh"


def test_ui_preferences_load_whitespace_only_values_default(tmp_path: Path) -> None:
    db = HistoryDB(tmp_path / "history.db")
    write_raw_settings_snapshot(db, '{"language": "   ", "speedUnit": "   "}')
    services = build_settings_services(store=db.settings_store())
    assert services.ui_preferences.language == "en"
    assert services.ui_preferences.speed_unit == "kmh"


def test_ui_preferences_speed_unit_invalid_raises() -> None:
    services = build_settings_services()
    with pytest.raises(ValueError, match="speed_unit"):
        services.ui_preferences.set_speed_unit("mph")


def test_ui_preferences_language_invalid_raises() -> None:
    services = build_settings_services()
    with pytest.raises(ValueError, match="language"):
        services.ui_preferences.set_language("fr")


def test_ui_preferences_time_zone_survives_a_restart(tmp_path: Path) -> None:
    db = HistoryDB(tmp_path / "history.db")
    services = build_settings_services(store=db.settings_store())
    assert services.ui_preferences.time_zone is None

    assert services.ui_preferences.set_time_zone("Europe/Amsterdam") == "Europe/Amsterdam"

    reloaded = build_settings_services(store=db.settings_store())
    assert reloaded.ui_preferences.time_zone == "Europe/Amsterdam"


def test_ui_preferences_reporting_the_same_time_zone_again_writes_nothing() -> None:
    """The browser reports its zone on every page load; only a change is saved."""
    store = _CountingStore()
    services = build_settings_services(store=store)
    services.ui_preferences.set_time_zone("Europe/Amsterdam")
    saves_after_first_report = store.saves

    services.ui_preferences.set_time_zone("Europe/Amsterdam")
    assert store.saves == saves_after_first_report
    services.ui_preferences.set_time_zone("America/New_York")
    assert store.saves == saves_after_first_report + 1


@pytest.mark.parametrize("value", ["", "Mars/Olympus_Mons", "Europe/../etc/passwd"])
def test_ui_preferences_unknown_time_zone_raises_and_keeps_the_stored_one(value: str) -> None:
    services = build_settings_services()
    services.ui_preferences.set_time_zone("Europe/Amsterdam")

    with pytest.raises(ValueError, match="time zone"):
        services.ui_preferences.set_time_zone(value)
    assert services.ui_preferences.time_zone == "Europe/Amsterdam"
