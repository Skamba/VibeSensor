"""HistoryDB input sanitization and warning-path coverage."""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest
from test_support.history_db_lifecycle import create_recording_run
from test_support.history_db_lifecycle import make_analysis_summary as _analysis
from test_support.persisted_analysis import make_persisted_analysis

from vibesensor.history.history_db import HistoryDB
from vibesensor.recording.sensor_frame_fields import sensor_frame_from_mapping


def test_create_run_sanitizes_non_finite_metadata(db: HistoryDB) -> None:
    create_recording_run(db, "run-nan", accel_scale_g_per_lsb=float("nan"))
    run = db.get_run("run-nan")
    assert run is not None
    assert run.metadata.accel_scale_g_per_lsb is None


@pytest.mark.parametrize("run_id", [pytest.param("", id="empty"), pytest.param("   ", id="blank")])
def test_append_samples_rejects_missing_run_id(db: HistoryDB, run_id: str) -> None:
    with pytest.raises(ValueError, match="run_id"):
        db.append_samples(run_id, [sensor_frame_from_mapping({"i": 1})])


# -- atomic state transition tests ---------------------------------------------


@pytest.mark.parametrize("terminal", ["complete", "error"])
def test_a_finished_run_keeps_its_result_when_a_late_one_arrives(
    db: HistoryDB, terminal: str
) -> None:
    create_recording_run(db, "run-t", sensor_model="a", sample_rate_hz=100)
    db.finalize_run("run-t", "2026-01-01T00:10:00Z")
    if terminal == "complete":
        assert db.store_analysis("run-t", make_persisted_analysis(_analysis("run-t")))
    else:
        assert db.store_analysis_error("run-t", "first failure")
    before = db.get_run("run-t")
    assert before is not None and before.status.value == terminal

    late_analysis = make_persisted_analysis(_analysis("run-t", top_causes=["unexpected"]))
    assert db.store_analysis("run-t", late_analysis) is False
    assert db.store_analysis_error("run-t", "late failure") is False

    assert db.get_run("run-t") == before


def test_delete_refuses_a_run_that_is_still_recording(db: HistoryDB) -> None:
    create_recording_run(db, "run-live")

    assert db.delete_run_if_safe("run-live") == "active"
    assert db.get_run("run-live") is not None


def test_reopening_a_current_version_db_restores_missing_schema_objects(tmp_path) -> None:
    path = tmp_path / "history.db"
    HistoryDB(path).close()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP INDEX idx_runs_status")

    HistoryDB(path).close()

    with closing(sqlite3.connect(path)) as conn:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    assert "idx_runs_status" in names
