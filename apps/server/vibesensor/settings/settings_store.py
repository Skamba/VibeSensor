"""SQLite storage of the one persisted settings snapshot row."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager

from vibesensor.common.time_utils import utc_now_iso
from vibesensor.settings.settings_snapshot import SettingsSnapshotPayload
from vibesensor.settings.snapshot_codec import (
    settings_snapshot_from_json,
    settings_snapshot_to_json,
)

__all__ = ["CursorScope", "SettingsSnapshotStore"]

type CursorScope = Callable[[], AbstractContextManager[sqlite3.Cursor]]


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

    def load(self) -> SettingsSnapshotPayload | None:
        with self._read() as cur:
            cur.execute("SELECT value_json FROM settings_snapshot WHERE id = 1")
            row = cur.fetchone()
        return None if row is None else settings_snapshot_from_json(row[0])

    def save(self, snapshot: SettingsSnapshotPayload) -> None:
        with self._write() as cur:
            cur.execute(
                "INSERT INTO settings_snapshot (id, value_json, updated_at) VALUES (1, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET value_json = excluded.value_json, "
                "updated_at = excluded.updated_at",
                (settings_snapshot_to_json(snapshot), utc_now_iso()),
            )
