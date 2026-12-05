"""History DBs with analyses stored under an older schema are re-analysed, not served."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from test_support.analysis import run_analysis
from test_support.history_db_lifecycle import create_recording_run
from test_support.persisted_analysis import make_persisted_analysis
from test_support.report_record_builders import report_sample

from vibesensor.domain.run_status import RunStatus
from vibesensor.history.history_db import HistoryDB

_OLD_RUN = "legacy-run"
_CURRENT_RUN = "current-run"


def _store_complete_run(db: HistoryDB, run_id: str) -> None:
    create_recording_run(db, run_id)
    db.finalize_run(run_id, "2026-01-01T00:05:00Z")
    summary = run_analysis(
        [
            report_sample(index, speed_kmh=60.0 + index, dominant_freq_hz=15.0, peak_amp_g=0.12)
            for index in range(4)
        ],
        language="en",
    )
    db.store_analysis(run_id, make_persisted_analysis(dict(summary)))


def _write_db_with_outdated_run(tmp_path: Path) -> Path:
    db_path = tmp_path / "history.db"
    db = HistoryDB(db_path)
    _store_complete_run(db, _OLD_RUN)
    _store_complete_run(db, _CURRENT_RUN)
    db.close()
    conn = sqlite3.connect(db_path)
    try:
        # Older versions also left a whole-run column behind.
        conn.execute("ALTER TABLE runs ADD COLUMN whole_run_artifact_manifest_json TEXT")
        (analysis_json,) = conn.execute(
            "SELECT analysis_json FROM runs WHERE run_id = ?", (_OLD_RUN,)
        ).fetchone()
        stored = json.loads(analysis_json)
        stored["_schema_version"] = 1
        stored.pop("diagnosis")
        stored["whole_run_diagnosis_summaries"] = []
        conn.execute(
            "UPDATE runs SET analysis_json = ? WHERE run_id = ?", (json.dumps(stored), _OLD_RUN)
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def test_outdated_analyses_are_cleared_and_requeued(tmp_path: Path) -> None:
    db = HistoryDB(_write_db_with_outdated_run(tmp_path))
    try:
        assert db.requeue_outdated_analyses() == [_OLD_RUN]
        assert db.requeue_outdated_analyses() == []
        assert db.stale_analyzing_run_ids() == [_OLD_RUN]

        old = db.get_run(_OLD_RUN)
        assert old is not None
        assert old.status == RunStatus.ANALYZING
        assert old.analysis is None
        # Analyzing again: no completion time until the new analysis is stored.
        assert old.analysis_completed_at is None

        current = db.get_run(_CURRENT_RUN)
        assert current is not None
        assert current.status == RunStatus.COMPLETE
        assert current.analysis is not None
        assert current.analysis.payload["diagnosis"]["verdict"] in {
            "fault",
            "weak_evidence",
            "no_fault",
        }
    finally:
        db.close()


@pytest.mark.parametrize(
    "analysis_json",
    [
        pytest.param('{"findings": [', id="malformed"),
        pytest.param("[1, 2]", id="not-an-object"),
        pytest.param("", id="empty"),
        pytest.param('{"findings": [], "top_causes": [], "warnings": []}', id="no-schema-version"),
    ],
)
def test_an_unreadable_stored_analysis_is_requeued_and_does_not_stop_startup(
    db: HistoryDB, analysis_json: str
) -> None:
    """Startup runs this before serving; afterwards every stored analysis is a readable one."""
    _store_complete_run(db, _CURRENT_RUN)
    create_recording_run(db, _OLD_RUN)
    with db._write() as cur:
        cur.execute(
            "UPDATE runs SET status = 'complete', analysis_json = ? WHERE run_id = ?",
            (analysis_json, _OLD_RUN),
        )

    assert db.requeue_outdated_analyses() == [_OLD_RUN]

    old = db.get_run(_OLD_RUN)
    assert old is not None
    assert (old.status, old.analysis, old.analysis_corrupt) == (RunStatus.ANALYZING, None, False)
    current = db.get_run(_CURRENT_RUN)
    assert current is not None and current.status == RunStatus.COMPLETE


def test_every_requeued_run_is_queued_again_however_many(db: HistoryDB) -> None:
    """Runs stay while the disk has room; an analysis schema bump re-analyses all of them."""
    run_ids = [f"run-{index:04d}" for index in range(1005)]
    with db._write() as cur:
        cur.executemany(
            "INSERT INTO runs (run_id, status, start_time_utc, metadata_json, created_at, "
            "analysis_json, analysis_completed_at) VALUES (?, 'complete', "
            "'2026-01-01T00:00:00Z', '{}', ?, '{\"_schema_version\": 1}', '2026-01-02T00:00:00Z')",
            [
                (run_id, f"2026-01-01T{index // 3600:02d}:{index // 60 % 60:02d}:{index % 60:02d}Z")
                for index, run_id in enumerate(run_ids)
            ],
        )

    assert db.requeue_outdated_analyses() == run_ids
    # What startup schedules for analysis, oldest first.
    assert db.stale_analyzing_run_ids() == run_ids
