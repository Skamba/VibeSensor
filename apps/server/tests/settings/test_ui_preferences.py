"""Focused tests for persisted UI language and speed-unit preferences."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_support.settings_services import write_raw_settings_snapshot

from vibesensor.history.history_db import HistoryDB
from vibesensor.settings.services import build_settings_services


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
