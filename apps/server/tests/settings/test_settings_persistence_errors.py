"""A failed settings write is reported and leaves settings unchanged; code bugs are not hidden."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from vibesensor.common.exceptions import PersistenceError
from vibesensor.history.history_db import HistoryDB
from vibesensor.settings.services import build_settings_services
from vibesensor.settings.settings_store import SettingsSnapshotStore


@pytest.mark.parametrize(
    ("error", "expected_type", "match"),
    [
        pytest.param(
            sqlite3.OperationalError("disk I/O error"),
            PersistenceError,
            "Failed to persist",
            id="sqlite-error-wrapped",
        ),
        pytest.param(TypeError("bad argument type"), TypeError, "bad argument", id="type-error"),
        pytest.param(AttributeError("no such method"), AttributeError, "no such", id="attr-error"),
        pytest.param(
            UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed"),
            UnicodeEncodeError,
            "surrogates",
            id="encode-error",
        ),
    ],
)
def test_failed_settings_write_keeps_the_previous_settings(
    tmp_path: Path,
    error: BaseException,
    expected_type: type[BaseException],
    match: str,
) -> None:
    services = build_settings_services(store=HistoryDB(tmp_path / "test.db").settings_store())
    before = services.car_settings.get_cars()

    with (
        patch.object(SettingsSnapshotStore, "save", side_effect=error),
        pytest.raises(expected_type, match=match),
    ):
        services.car_settings.add_car({"name": "Test"})

    assert services.car_settings.get_cars() == before
