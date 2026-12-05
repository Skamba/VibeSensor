"""Open the history DB; move one this version cannot use aside and start a fresh one.

Without this, a database file the server cannot open (a damaged header after a
power cut, or a schema version other than the current one, for which there is
no migration) fails every start, and systemd restarts the server forever with
no UI to say why.

The unusable database is moved, never copied: a rename costs no disk space and
cannot fill the SD card however often it happens. It goes into its own
directory under ``history-db-backups/`` with its WAL files and the raw-capture
directory its runs point to, so moving the directory's contents back restores
everything. Only the newest ``MAX_QUARANTINED_DATABASES`` are kept.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from vibesensor.history.db_schema import IncompatibleHistoryDatabaseError
from vibesensor.history.history_db import HistoryDB
from vibesensor.history.raw_capture_store import RAW_CAPTURE_DIR_NAME

__all__ = [
    "MAX_QUARANTINED_DATABASES",
    "QUARANTINE_DIR_NAME",
    "list_quarantined_databases",
    "open_history_db",
]

LOGGER = logging.getLogger(__name__)

QUARANTINE_DIR_NAME = "history-db-backups"
MAX_QUARANTINED_DATABASES = 2
"""Quarantined databases kept; older ones are deleted when a new one is added."""

_SQLITE_SIDECAR_SUFFIXES = ("", "-wal", "-shm")
_UNREADABLE_SQLITE_CODES = frozenset({sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT})


def _unusable_reason(exc: Exception) -> str | None:
    """A short code when *exc* means the file itself can never be opened by this version."""
    if isinstance(exc, IncompatibleHistoryDatabaseError):
        return f"{exc.reason}-v{exc.version}"
    if isinstance(exc, sqlite3.DatabaseError):
        # The low byte is the primary result code; a full disk, a locked file or
        # a missing permission is not a reason to set the database aside.
        code = getattr(exc, "sqlite_errorcode", None)
        if isinstance(code, int) and (code & 0xFF) in _UNREADABLE_SQLITE_CODES:
            return "unreadable"
    return None


def list_quarantined_databases(db_path: Path) -> list[str]:
    """Names of the entries under ``history-db-backups/`` next to *db_path*, oldest first."""
    quarantine_dir = db_path.parent / QUARANTINE_DIR_NAME
    try:
        entries = sorted(
            quarantine_dir.iterdir(),
            key=lambda entry: (entry.stat().st_mtime_ns, entry.name),
        )
    except OSError:
        return []
    return [entry.name for entry in entries]


def _quarantine(db_path: Path, reason: str, *, now: datetime) -> Path:
    """Move the database, its WAL files and its raw captures into a new quarantine directory."""
    quarantine_dir = db_path.parent / QUARANTINE_DIR_NAME
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{db_path.stem}.{reason}-{now.strftime('%Y%m%dT%H%M%SZ')}"
    # Its own directory even when the last quarantine was in the same second:
    # moving into that one would overwrite the database it holds.
    target = quarantine_dir / stem
    attempt = 1
    while True:
        try:
            target.mkdir()
            break
        except FileExistsError:
            attempt += 1
            target = quarantine_dir / f"{stem}-{attempt}"
    for suffix in _SQLITE_SIDECAR_SUFFIXES:
        source = db_path.with_name(db_path.name + suffix)
        if source.exists():
            source.replace(target / source.name)
    raw_capture_dir = db_path.parent / RAW_CAPTURE_DIR_NAME
    if raw_capture_dir.is_dir():
        raw_capture_dir.replace(target / RAW_CAPTURE_DIR_NAME)
    # The one just made is always kept: modification times follow the wall
    # clock, which on a Pi without an RTC can be behind the older ones'.
    older = [name for name in list_quarantined_databases(db_path) if name != target.name]
    for name in older[: max(0, len(older) - (MAX_QUARANTINED_DATABASES - 1))]:
        stale = quarantine_dir / name
        LOGGER.warning("Deleting old quarantined history database %s", stale)
        if stale.is_dir():
            shutil.rmtree(stale, ignore_errors=True)
        else:
            stale.unlink(missing_ok=True)
    return target


def open_history_db(
    db_path: Path,
    *,
    corruption_reporter: Callable[[str], None] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> HistoryDB:
    """Open the history DB at *db_path*, setting an unusable file aside first.

    An unusable file is one that is not a SQLite database, is malformed beyond
    opening, or has another schema version. Any other failure (permissions, a
    full or read-only disk) is raised unchanged, as is a failure to move the
    file.
    """
    try:
        return HistoryDB(db_path, corruption_reporter=corruption_reporter)
    except (IncompatibleHistoryDatabaseError, sqlite3.DatabaseError) as exc:
        reason = _unusable_reason(exc)
        if reason is None or str(db_path) == ":memory:":
            raise
        LOGGER.critical(
            "History DB at %s cannot be used by this version (%s): %s. "
            "Moving it aside and starting with an empty history.",
            db_path,
            reason,
            exc,
        )
        try:
            target = _quarantine(db_path, reason, now=now())
        except OSError:
            LOGGER.critical("Could not move the unusable history DB aside", exc_info=True)
            raise exc from None
    LOGGER.critical(
        "The previous history, settings and raw captures are in %s; see "
        "docs/operational-runbooks.md to restore them.",
        target,
    )
    return HistoryDB(db_path, corruption_reporter=corruption_reporter)
