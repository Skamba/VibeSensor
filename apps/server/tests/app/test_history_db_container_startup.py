"""Focused startup-maintenance coverage for history DB container wiring."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from test_support.history_db_lifecycle import (
    create_analyzing_run,
    create_completed_run,
    create_corrupted_history_db,
)
from test_support.history_db_sql import execute_statements

from vibesensor.app import composition as history_composition
from vibesensor.app.config_loader import load_config
from vibesensor.domain.run_status import RunStatus
from vibesensor.history.history_db import HistoryDB


class _RecordingHistoryDB:
    """Records startup maintenance calls in order; optionally fails summary pruning."""

    def __init__(self, *, corrupted: bool, prune_error: Exception | None = None) -> None:
        self.corruption_detected = corrupted
        self.calls: list[tuple[str, int | None]] = []
        self._prune_error = prune_error

    def recover_interrupted_runs(self) -> list[str]:
        self.calls.append(("recover", None))
        return []

    def prune_oldest_runs_for_free_space(
        self, min_free_bytes: int, *, disk_free_bytes: object
    ) -> list[str]:
        assert callable(disk_free_bytes)
        self.calls.append(("prune", min_free_bytes))
        if self._prune_error is not None:
            raise self._prune_error
        return ["oldest", "next-oldest"]


def _create_history_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    corrupted: bool = False,
    prune_error: Exception | None = None,
) -> tuple[object, _RecordingHistoryDB]:
    fake_history = _RecordingHistoryDB(corrupted=corrupted, prune_error=prune_error)

    def _fake_history_db(_path: Path, *, corruption_reporter=None) -> _RecordingHistoryDB:
        assert corruption_reporter is not None
        return fake_history

    monkeypatch.setattr(history_composition, "open_history_db", _fake_history_db)
    config = SimpleNamespace(
        storage=SimpleNamespace(history_db_path=tmp_path / "history.db"),
    )
    result = history_composition.create_history_db(
        config,
        corruption_reporter=lambda _details: None,
    )
    return result, fake_history


def test_create_history_db_recovers_then_prunes_on_startup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, fake_history = _create_history_db(tmp_path, monkeypatch)

    assert result is fake_history
    assert fake_history.calls == [
        ("recover", None),
        ("prune", history_composition.RUN_HISTORY_MIN_FREE_BYTES),
    ]


def test_create_history_db_continues_when_retention_prune_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level("WARNING"):
        result, fake_history = _create_history_db(
            tmp_path,
            monkeypatch,
            prune_error=sqlite3.OperationalError("prune failed"),
        )

    assert result is fake_history
    assert "Failed to free disk space for the run history at startup" in caplog.text


def test_build_runtime_starts_on_an_unreadable_history_db_and_reports_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A damaged DB file means a fresh history and a health flag, not a restart loop."""
    db_path = tmp_path / "history.db"
    db_path.write_bytes(b"not a sqlite file " * 512)
    monkeypatch.setenv("VIBESENSOR_SERVE_STATIC", "0")
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump({"storage": {"history_db_path": str(db_path)}}), encoding="utf-8"
    )

    runtime = history_composition.build_runtime(load_config(config_path))
    try:
        health_state = runtime.lifecycle.health_state
        assert len(health_state.history_db_quarantined) == 1
        assert health_state.history_db_quarantined[0].startswith("history.unreadable-")
        assert health_state.db_corruption_detected is False
        assert runtime.lifecycle.history_db.list_runs() == []
    finally:
        runtime.lifecycle.run_recorder.shutdown_report(1.0)
        runtime.lifecycle.history_db.close()


def _store_runs_a_write_disabled_start_finds(db: HistoryDB) -> None:
    create_analyzing_run(db, "run-analyzing")
    create_completed_run(db, "run-outdated")
    # An analysis stored by an older release: a writable start would re-queue it.
    execute_statements(
        db,
        (
            "UPDATE runs SET analysis_json = json_set(analysis_json, '$._schema_version', 1) "
            "WHERE run_id = 'run-outdated'",
            (),
        ),
    )


def test_build_runtime_starts_on_a_write_disabled_history_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A DB that fails quick_check stays readable with writes disabled; it must not stop the start.

    Every startup step that writes is skipped: recovering cut-off runs, freeing
    space, re-queuing outdated analyses, and re-analysing analyzing runs (whose
    result could not be stored).
    """
    db_path = create_corrupted_history_db(
        tmp_path, prepare=_store_runs_a_write_disabled_start_finds
    )
    monkeypatch.setenv("VIBESENSOR_SERVE_STATIC", "0")
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump({"storage": {"history_db_path": str(db_path)}}), encoding="utf-8"
    )

    with caplog.at_level("INFO"):
        runtime = history_composition.build_runtime(load_config(config_path))
    try:
        history = runtime.lifecycle.history_db
        assert runtime.lifecycle.health_state.db_corruption_detected is True
        statuses = {run.run_id: run.status for run in history.list_runs()}
        assert statuses == {
            "run-corrupt": RunStatus.RECORDING,
            "run-analyzing": RunStatus.ANALYZING,
            "run-outdated": RunStatus.COMPLETE,
        }
        # Its result could not be stored: the analyzing run is not analysed again.
        assert "Analysis queued for run" not in caplog.text
        assert "not re-analysing any run at startup" in caplog.text
    finally:
        runtime.lifecycle.run_recorder.shutdown_report(1.0)
        runtime.lifecycle.history_db.close()


@pytest.mark.parametrize("db_corrupt", [True, False], ids=["write-disabled-db", "healthy-db"])
def test_an_update_started_here_tells_its_boot_check_whether_the_db_was_already_corrupt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    db_corrupt: bool,
) -> None:
    """The started server hands its corruption state to the updater it builds.

    Without it, the boot check reverts every update on a device whose history DB
    already failed quick_check: the previous version opens the same damaged file.
    """
    from test_support.venv_slots import add_slot, make_legacy_venv

    from vibesensor.updates.venv_slots import VenvSlots

    repo = tmp_path / "repo"
    slots = VenvSlots(make_legacy_venv(repo / "apps" / "server" / ".venv"))
    slots.adopt("1.0")
    add_slot(slots, "2.0")
    monkeypatch.setenv("VIBESENSOR_REPO_PATH", str(repo))
    monkeypatch.setenv("VIBESENSOR_SERVE_STATIC", "0")
    db_path = (
        create_corrupted_history_db(tmp_path) if db_corrupt else tmp_path / "data" / "history.db"
    )
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump({"storage": {"history_db_path": str(db_path)}}), encoding="utf-8"
    )

    runtime = history_composition.build_runtime(load_config(config_path))
    try:
        assert runtime.lifecycle.health_state.db_corruption_detected is db_corrupt
        # The last step of an update: arm the boot check and switch to the new slot.
        runtime.lifecycle.update_manager._job._installer.activate("2.0")

        pending = slots.pending_boot()
        assert pending is not None
        assert pending.candidate == "2.0"
        assert pending.db_corrupt_before is db_corrupt
    finally:
        runtime.lifecycle.run_recorder.shutdown_report(1.0)
        runtime.lifecycle.history_db.close()
