"""A history DB this version cannot open: rejected by HistoryDB, set aside by open_history_db."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_support.history_db_lifecycle import create_recording_run

from vibesensor.history.db_quarantine import (
    MAX_QUARANTINED_DATABASES,
    list_quarantined_databases,
    open_history_db,
)
from vibesensor.history.db_schema import SCHEMA_VERSION, IncompatibleHistoryDatabaseError
from vibesensor.history.history_db import HistoryDB

_NOW = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)


def _write_old_schema_db(db_path: Path, *, version: int) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE runs (run_id TEXT PRIMARY KEY, status TEXT, metadata_json TEXT)")
        conn.execute(
            "INSERT INTO runs (run_id, status, metadata_json) VALUES (?, ?, ?)",
            ("run-previous", "complete", json.dumps({"run_id": "run-previous"})),
        )
        conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()
    finally:
        conn.close()


def _set_user_version(db_path: Path, version: int) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()
    finally:
        conn.close()


def _stored_run_ids(db_path: Path) -> list[str]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return [str(row[0]) for row in conn.execute("SELECT run_id FROM runs")]
    finally:
        conn.close()


def _files_under(path: Path) -> set[str]:
    return {str(entry.relative_to(path)) for entry in path.rglob("*") if entry.is_file()}


# -- HistoryDB itself only rejects ---------------------------------------------


@pytest.mark.parametrize("version", [1, 11, 12, 13, 14])
def test_history_db_rejects_an_older_schema_and_leaves_the_file_alone(
    tmp_path: Path, version: int
) -> None:
    db_path = tmp_path / "history.db"
    _write_old_schema_db(db_path, version=version)

    with pytest.raises(IncompatibleHistoryDatabaseError, match="incompatible") as excinfo:
        HistoryDB(db_path)

    assert (excinfo.value.reason, excinfo.value.version) == ("unsupported-schema", version)
    assert _stored_run_ids(db_path) == ["run-previous"]
    assert not (tmp_path / "history-db-backups").exists()


def test_history_db_rejects_a_newer_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "history.db"
    HistoryDB(db_path).close()
    _set_user_version(db_path, SCHEMA_VERSION + 1)

    with pytest.raises(IncompatibleHistoryDatabaseError, match="newer than supported") as excinfo:
        HistoryDB(db_path)

    assert excinfo.value.reason == "newer-schema"


def test_history_db_rejects_a_legacy_schema_meta_table(tmp_path: Path) -> None:
    db_path = tmp_path / "history.db"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE schema_meta (schema_version INTEGER NOT NULL)")
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(IncompatibleHistoryDatabaseError, match="legacy schema_meta") as excinfo:
        HistoryDB(db_path)

    assert excinfo.value.reason == "legacy-schema-meta"


# -- open_history_db sets the file aside and starts fresh ----------------------


def test_file_that_is_not_a_database_is_set_aside_and_a_fresh_db_opens(tmp_path: Path) -> None:
    """A header damaged by a power cut must not keep the server from starting."""
    db_path = tmp_path / "history.db"
    garbage = bytes(range(256)) * 32
    db_path.write_bytes(garbage)
    with pytest.raises(sqlite3.DatabaseError, match="not a database"):
        HistoryDB(db_path)

    db = open_history_db(db_path, now=lambda: _NOW)
    try:
        create_recording_run(db, "run-after-reset")
        assert [run.run_id for run in db.list_runs()] == ["run-after-reset"]
        assert db.corruption_detected is False
    finally:
        db.close()

    assert list_quarantined_databases(db_path) == ["history.unreadable-20261129T120000Z"]
    quarantined = tmp_path / "history-db-backups" / "history.unreadable-20261129T120000Z"
    assert (quarantined / "history.db").read_bytes() == garbage


def test_other_schema_version_is_set_aside_with_its_raw_captures(tmp_path: Path) -> None:
    db_path = tmp_path / "history.db"
    _write_old_schema_db(db_path, version=14)
    (tmp_path / "raw-runs" / "run-previous").mkdir(parents=True)
    (tmp_path / "raw-runs" / "run-previous" / "manifest.json").write_text("{}", encoding="utf-8")
    (tmp_path / "clock_state.json").write_text("{}", encoding="utf-8")

    open_history_db(db_path, now=lambda: _NOW).close()

    quarantined = (
        tmp_path / "history-db-backups" / "history.unsupported-schema-v14-20261129T120000Z"
    )
    assert _files_under(quarantined) == {
        "history.db",
        "raw-runs/run-previous/manifest.json",
    }
    assert _stored_run_ids(quarantined / "history.db") == ["run-previous"]
    assert not (tmp_path / "raw-runs").exists()
    assert (tmp_path / "clock_state.json").exists()  # not the history's


def test_moving_the_quarantined_files_back_restores_the_history(tmp_path: Path) -> None:
    db_path = tmp_path / "history.db"
    db = HistoryDB(db_path)
    create_recording_run(db, "run-kept")
    db.close()
    _set_user_version(db_path, SCHEMA_VERSION + 1)

    open_history_db(db_path, now=lambda: _NOW).close()
    (quarantined,) = (tmp_path / "history-db-backups").iterdir()
    for stale in tmp_path.glob("history.db*"):
        stale.unlink()
    for entry in quarantined.iterdir():
        entry.replace(tmp_path / entry.name)
    quarantined.rmdir()
    _set_user_version(db_path, SCHEMA_VERSION)

    restored = open_history_db(db_path)
    try:
        assert [run.run_id for run in restored.list_runs()] == ["run-kept"]
    finally:
        restored.close()
    assert list_quarantined_databases(db_path) == []


def test_repeated_quarantine_keeps_only_the_newest_databases(tmp_path: Path) -> None:
    """A server restarted in a loop on a bad DB must not fill the SD card."""
    db_path = tmp_path / "history.db"
    legacy_backup = tmp_path / "history-db-backups" / "history.incompatible-v1-old-20250101.db"
    legacy_backup.parent.mkdir()
    legacy_backup.write_bytes(b"copy written by an older release")

    for lap in range(6):
        for stale in tmp_path.glob("history.db*"):
            stale.unlink()
        db_path.write_bytes(b"garbage " * 1024)
        open_history_db(db_path, now=lambda lap=lap: _NOW + timedelta(seconds=lap)).close()

    assert list_quarantined_databases(db_path) == [
        "history.unreadable-20261129T120004Z",
        "history.unreadable-20261129T120005Z",
    ]
    assert len(list_quarantined_databases(db_path)) == MAX_QUARANTINED_DATABASES


def test_healthy_database_is_opened_in_place(tmp_path: Path) -> None:
    db_path = tmp_path / "history.db"
    db = HistoryDB(db_path)
    create_recording_run(db, "run-kept")
    db.close()

    reopened = open_history_db(db_path)
    try:
        assert [run.run_id for run in reopened.list_runs()] == ["run-kept"]
    finally:
        reopened.close()
    assert not (tmp_path / "history-db-backups").exists()


def test_failure_that_is_not_the_files_fault_is_raised_and_nothing_is_moved(
    tmp_path: Path,
) -> None:
    """A locked or unwritable database is not a reason to throw the history away."""
    db_path = tmp_path / "missing-dir-is-a-file" / "history.db"
    db_path.parent.write_text("not a directory", encoding="utf-8")

    with pytest.raises(OSError):
        open_history_db(db_path)

    assert not (tmp_path / "history-db-backups").exists()


def test_operational_sqlite_error_is_raised_and_nothing_is_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "history.db"
    HistoryDB(db_path).close()

    def _locked(self: HistoryDB) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(HistoryDB, "_open", _locked)

    with pytest.raises(sqlite3.OperationalError, match="locked"):
        open_history_db(db_path)

    assert db_path.exists()
    assert not (tmp_path / "history-db-backups").exists()


def _quarantine_garbage(db_path: Path, *, now: datetime, content: bytes = b"garbage ") -> None:
    for stale in db_path.parent.glob("history.db*"):
        stale.unlink()
    db_path.write_bytes(content * 1024)
    open_history_db(db_path, now=lambda: now).close()


def test_the_database_just_moved_aside_is_kept_when_older_ones_look_newer(
    tmp_path: Path,
) -> None:
    """A Pi without an RTC boots with its clock behind: older quarantines then
    carry later modification times than the one just made, which must survive."""
    db_path = tmp_path / "history.db"
    for lap in range(2):
        _quarantine_garbage(db_path, now=_NOW + timedelta(days=30, seconds=lap))
    future_ns = int((_NOW + timedelta(days=60)).timestamp() * 1e9)
    for name in list_quarantined_databases(db_path):
        os.utime(tmp_path / "history-db-backups" / name, ns=(future_ns, future_ns))

    _quarantine_garbage(db_path, now=_NOW, content=b"newest  ")

    kept = list_quarantined_databases(db_path)
    assert len(kept) == MAX_QUARANTINED_DATABASES
    newest = tmp_path / "history-db-backups" / "history.unreadable-20261129T120000Z"
    assert newest.name in kept
    assert (newest / "history.db").read_bytes().startswith(b"newest  ")


def test_two_quarantines_in_one_second_keep_both_databases(tmp_path: Path) -> None:
    db_path = tmp_path / "history.db"
    _quarantine_garbage(db_path, now=_NOW, content=b"first   ")
    (tmp_path / "raw-runs" / "run-a").mkdir(parents=True)
    _quarantine_garbage(db_path, now=_NOW, content=b"second  ")

    backups = tmp_path / "history-db-backups"
    assert sorted(list_quarantined_databases(db_path)) == [
        "history.unreadable-20261129T120000Z",
        "history.unreadable-20261129T120000Z-2",
    ]
    assert (
        (backups / "history.unreadable-20261129T120000Z" / "history.db")
        .read_bytes()
        .startswith(b"first   ")
    )
    second = backups / "history.unreadable-20261129T120000Z-2"
    assert (second / "history.db").read_bytes().startswith(b"second  ")
    assert (second / "raw-runs" / "run-a").is_dir()
