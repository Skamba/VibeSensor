"""SQLite storage of the one persisted settings snapshot row."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager

import msgspec

from vibesensor.common.time_utils import utc_now_iso
from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.settings.car_config import CarConfigPayload
from vibesensor.settings.settings_types import LanguageCode, SpeedUnitCode

__all__ = ["CursorScope", "SensorConfigRecord", "SettingsSnapshot", "SettingsSnapshotStore"]

LOGGER = logging.getLogger(__name__)

type CursorScope = Callable[[], AbstractContextManager[sqlite3.Cursor]]


class SensorConfigRecord(msgspec.Struct, kw_only=True, frozen=True):
    name: str = ""
    location_code: str = ""


class SettingsSnapshot(msgspec.Struct, kw_only=True, frozen=True):
    """The stored JSON. A key missing from an older version's row takes its default."""

    cars: list[CarConfigPayload] = msgspec.field(default_factory=list)
    activeCarId: str | None = None
    speedSource: SpeedSourceKind = SpeedSourceKind.GPS
    # Absent in snapshots saved before the choice was recorded (or dropped by an
    # encoder that lacked it); the speed-source config then infers it.
    speedSourceChosen: bool | None = None
    manualSpeedKph: float | None = None
    staleTimeoutS: float = 10.0
    obdDeviceMac: str | None = None
    obdDeviceName: str | None = None
    language: LanguageCode = "en"
    speedUnit: SpeedUnitCode = "kmh"
    timeZone: str | None = None
    sensorsByMac: dict[str, SensorConfigRecord] = msgspec.field(default_factory=dict)


class SettingsSnapshotStore:
    """Read and write the ``settings_snapshot`` table through borrowed cursors.

    The owner of the SQLite file supplies the two cursor scopes: *read* yields a
    cursor for a query, *write* yields one whose statements are committed when
    the scope ends and rolled back when it raises. ``HistoryDB.settings_store``
    builds the store for the app's database file.
    """

    __slots__ = ("_read", "_write")

    def __init__(self, *, read: CursorScope, write: CursorScope) -> None:
        self._read = read
        self._write = write

    def load(self) -> SettingsSnapshot | None:
        """The stored settings; ``None`` when there are none or they cannot be read."""
        with self._read() as cur:
            cur.execute("SELECT value_json FROM settings_snapshot WHERE id = 1")
            row = cur.fetchone()
        if row is None or not row[0]:
            return None
        try:
            return msgspec.json.decode(row[0], type=SettingsSnapshot)
        except msgspec.DecodeError:
            LOGGER.warning(
                "Skipping invalid JSON payload while reading settings_snapshot", exc_info=True
            )
            return None

    def save(self, snapshot: SettingsSnapshot) -> None:
        value_json = msgspec.json.encode(snapshot).decode("utf-8")
        with self._write() as cur:
            cur.execute(
                "INSERT INTO settings_snapshot (id, value_json, updated_at) VALUES (1, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET value_json = excluded.value_json, "
                "updated_at = excluded.updated_at",
                (value_json, utc_now_iso()),
            )
