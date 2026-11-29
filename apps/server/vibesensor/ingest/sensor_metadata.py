"""Persisted sensor metadata and user-name coordination for ``SensorRegistry``."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterable
from threading import RLock
from typing import TYPE_CHECKING

from vibesensor.domain.sensor import normalize_sensor_id

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB
    from vibesensor.ingest.registry import SensorRecord

LOGGER = logging.getLogger(__name__)

GetOrCreateRecord = Callable[[str], "SensorRecord"]

__all__ = ["SensorMetadataManager", "sanitize_sensor_name"]


def sanitize_sensor_name(name: str) -> str:
    """Strip control chars and enforce the 32-byte persisted/display name cap."""

    clean = "".join(c for c in name if (o := ord(c)) >= 0x20 and o != 0x7F)
    clean = clean.strip()
    if not clean:
        return ""

    encoded = clean.encode("utf-8", errors="ignore")
    if len(encoded) <= 32:
        return clean
    return encoded[:32].decode("utf-8", errors="ignore")


class SensorMetadataManager:
    """Own persisted sensor names and related metadata mutations."""

    def __init__(
        self,
        *,
        lock: RLock,
        get_or_create: GetOrCreateRecord,
        db: HistoryDB | None = None,
    ) -> None:
        self._lock = lock
        self._get_or_create = get_or_create
        self._db = db
        self._user_names: dict[str, str] = {}
        self._load_persisted_names()

    def _load_persisted_names(self) -> None:
        if self._db is None:
            return
        try:
            rows = self._db.list_sensor_names()
        except (sqlite3.Error, OSError) as exc:
            LOGGER.warning("Could not load persisted sensor names from DB: %s", exc)
            return

        with self._lock:
            for sensor_id, name in rows.items():
                clean = sanitize_sensor_name(name)
                if clean:
                    self._user_names[sensor_id] = clean

    def _persist_name(self, sensor_id: str, name: str) -> None:
        if self._db is None:
            return
        try:
            self._db.upsert_sensor_name(sensor_id, name)
        except (sqlite3.Error, OSError):
            LOGGER.warning("Failed to persist sensor name to DB", exc_info=True)

    def _delete_persisted_name(self, sensor_id: str) -> None:
        if self._db is None:
            return
        try:
            self._db.delete_sensor_name(sensor_id)
        except (sqlite3.Error, OSError):
            LOGGER.warning("Failed to delete sensor name from DB", exc_info=True)

    @staticmethod
    def _default_name(sensor_id: str) -> str:
        return f"sensor-{sensor_id[-4:]}"

    def default_name_for(self, sensor_id: str) -> str:
        normalized = normalize_sensor_id(sensor_id)
        with self._lock:
            return self._user_names.get(normalized, self._default_name(normalized))

    def apply_advertised_name(self, record: SensorRecord, advertised_name: str) -> None:
        with self._lock:
            if record.sensor_id in self._user_names:
                return
            clean = sanitize_sensor_name(advertised_name)
            if clean:
                record.name = clean

    def set_name(self, sensor_id: str, name: str) -> SensorRecord:
        clean = sanitize_sensor_name(name)
        if not clean:
            raise ValueError("Name must be non-empty and <=32 UTF-8 bytes")

        with self._lock:
            record = self._get_or_create(sensor_id)
            record.name = clean
            self._user_names[record.sensor_id] = clean
            normalized = record.sensor_id

        self._persist_name(normalized, clean)
        return record

    def clear_name(self, sensor_id: str) -> SensorRecord:
        with self._lock:
            record = self._get_or_create(sensor_id)
            record.name = self._default_name(record.sensor_id)
            self._user_names.pop(record.sensor_id, None)
            normalized = record.sensor_id

        self._delete_persisted_name(normalized)
        return record

    def discard_name(self, sensor_id: str) -> bool:
        normalized = normalize_sensor_id(sensor_id)
        with self._lock:
            existed = normalized in self._user_names
            self._user_names.pop(normalized, None)

        if existed:
            self._delete_persisted_name(normalized)
        return existed

    def known_sensor_ids(self, active_sensor_ids: Iterable[str]) -> list[str]:
        with self._lock:
            return sorted(set(active_sensor_ids) | set(self._user_names))
