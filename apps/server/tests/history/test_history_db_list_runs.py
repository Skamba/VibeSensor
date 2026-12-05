"""Focused list-run projection coverage for HistoryDB."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_support.history_db_lifecycle import (
    create_completed_run,
    create_corrupted_history_db,
    create_recording_run,
)
from test_support.history_db_lifecycle import make_run_metadata as _metadata
from test_support.history_db_sql import execute_statements as _execute_statements
from test_support.persisted_analysis import make_persisted_analysis

from vibesensor.history import db_projection
from vibesensor.history.history_db import HistoryDB
from vibesensor.summary.persisted_analysis import PERSISTED_ANALYSIS_SCHEMA_VERSION


def test_list_runs_includes_recorded_car_name(db: HistoryDB) -> None:
    create_recording_run(db, "run-car", active_car_snapshot={"name": "Track Car"})

    run = db.list_runs()[0]

    assert run.car_name == "Track Car"


def test_list_runs_uses_denormalized_car_name_when_metadata_json_is_invalid(
    db: HistoryDB,
) -> None:
    create_recording_run(db, "run-car", active_car_snapshot={"name": "Track Car"})
    _execute_statements(
        db,
        (
            "UPDATE runs SET metadata_json = ? WHERE run_id = ?",
            ("[1, 2, 3]", "run-car"),
        ),
    )

    run = db.list_runs()[0]

    assert run.car_name == "Track Car"


def test_update_run_metadata_refreshes_list_run_car_name(db: HistoryDB) -> None:
    create_recording_run(db, "run-meta", active_car_snapshot={"name": "Track Car"})

    updated = db.update_run_metadata(
        "run-meta",
        _metadata("run-meta", active_car_snapshot={"name": "Updated Car"}),
    )

    listed_run = db.list_runs()[0]

    assert updated is True
    assert listed_run.car_name == "Updated Car"


def test_list_runs_projects_degraded_raw_capture_finalize_state(
    db: HistoryDB,
) -> None:
    db.create_run(
        "run-degraded",
        "2026-01-01T00:00:00Z",
        _metadata(
            "run-degraded",
            raw_capture_finalize={
                "status": "timeout",
                "queue_depth": 3,
                "error_summary": "raw capture finalize timed out",
            },
        ),
    )

    run = db.list_runs()[0]

    assert run.lifecycle is not None
    assert run.lifecycle.raw_capture == "degraded"
    assert run.lifecycle.post_analysis == "pending"
    assert run.artifact_availability is not None
    assert run.artifact_availability.raw_capture == "degraded"
    assert run.raw_capture_finalize is not None
    assert run.raw_capture_finalize.status == "timeout"
    assert run.raw_capture_finalize.queue_depth == 3
    assert run.raw_capture_finalize.error_summary == "raw capture finalize timed out"


def test_get_run_projects_raw_capture_finalize_state(db: HistoryDB) -> None:
    db.create_run(
        "run-degraded",
        "2026-01-01T00:00:00Z",
        _metadata(
            "run-degraded",
            raw_capture_finalize={
                "status": "failed",
                "queue_depth": 1,
                "error_summary": "write worker crashed",
            },
        ),
    )

    run = db.get_run("run-degraded")

    assert run is not None
    assert run.lifecycle is not None
    assert run.lifecycle.raw_capture == "degraded"
    assert run.lifecycle.post_analysis == "pending"
    assert run.artifact_availability is not None
    assert run.artifact_availability.raw_capture == "degraded"
    assert run.raw_capture_finalize is not None
    assert run.raw_capture_finalize.status == "failed"
    assert run.raw_capture_finalize.queue_depth == 1
    assert run.raw_capture_finalize.error_summary == "write worker crashed"
    assert run.metadata.raw_capture_finalize is not None
    assert run.metadata.raw_capture_finalize.status == "failed"


def test_list_runs_lists_every_run_however_many(db: HistoryDB) -> None:
    """History has no paging: a run left out of the list could not be opened or deleted."""
    run_ids = [f"run-{index:04d}" for index in range(501)]
    with db._write() as cur:
        cur.executemany(
            "INSERT INTO runs (run_id, status, start_time_utc, metadata_json, created_at) "
            "VALUES (?, 'error', '2026-01-01T00:00:00Z', '{}', ?)",
            [
                (run_id, f"2026-01-01T00:{index // 60:02d}:{index % 60:02d}Z")
                for index, run_id in enumerate(run_ids)
            ],
        )

    listed = [run.run_id for run in db.list_runs()]

    assert listed == run_ids[::-1]


_CURRENT_ANALYSIS = {"findings": [], "top_causes": [], "warnings": []}


@pytest.mark.parametrize(
    ("analysis_json", "post_analysis"),
    [
        pytest.param(None, "degraded", id="none"),
        pytest.param(
            json.dumps({**_CURRENT_ANALYSIS, "_schema_version": PERSISTED_ANALYSIS_SCHEMA_VERSION}),
            "ready",
            id="current-schema",
        ),
        # Startup sends each unusable one back to analysis.
        pytest.param(
            json.dumps(
                {**_CURRENT_ANALYSIS, "_schema_version": PERSISTED_ANALYSIS_SCHEMA_VERSION - 1}
            ),
            "pending",
            id="older-schema",
        ),
        pytest.param(json.dumps(_CURRENT_ANALYSIS), "pending", id="no-schema-version"),
        pytest.param("[1, 2]", "pending", id="not-an-object"),
        pytest.param('{"findings": [', "pending", id="malformed"),
    ],
)
def test_after_startup_the_list_judges_an_analysis_as_opening_the_run_does(
    db: HistoryDB, analysis_json: str | None, post_analysis: str
) -> None:
    """The list never loads an analysis; startup's re-queue keeps it truthful."""
    create_recording_run(db, "run-a")
    _execute_statements(
        db,
        (
            "UPDATE runs SET status = 'complete', analysis_json = ? WHERE run_id = ?",
            (analysis_json, "run-a"),
        ),
    )
    db.requeue_outdated_analyses()

    (listed,) = db.list_runs()
    opened = db.get_run("run-a")

    assert opened is not None
    assert listed.lifecycle == opened.lifecycle
    assert listed.lifecycle is not None
    assert listed.lifecycle.post_analysis == post_analysis


@pytest.mark.parametrize(
    ("analysis_json", "post_analysis"),
    [
        pytest.param(
            json.dumps({**_CURRENT_ANALYSIS, "_schema_version": PERSISTED_ANALYSIS_SCHEMA_VERSION}),
            "ready",
            id="current-schema",
        ),
        pytest.param(
            json.dumps(
                {**_CURRENT_ANALYSIS, "_schema_version": PERSISTED_ANALYSIS_SCHEMA_VERSION - 1}
            ),
            "degraded",
            id="older-schema",
        ),
        pytest.param("[1, 2]", "degraded", id="not-an-object"),
        pytest.param('{"findings": [', "degraded", id="malformed"),
        pytest.param("", "degraded", id="empty"),
    ],
)
def test_a_write_disabled_db_lists_an_analysis_as_opening_the_run_does(
    tmp_path: Path, analysis_json: str, post_analysis: str
) -> None:
    """Startup cannot re-queue an unusable analysis in a DB that failed quick_check."""

    def store_damaged_analysis(db: HistoryDB) -> None:
        create_completed_run(db, "run-a")
        _execute_statements(
            db, ("UPDATE runs SET analysis_json = ? WHERE run_id = 'run-a'", (analysis_json,))
        )

    db = HistoryDB(create_corrupted_history_db(tmp_path, prepare=store_damaged_analysis))
    try:
        assert db.corruption_detected
        listed = next(run for run in db.list_runs() if run.run_id == "run-a")
        opened = db.get_run("run-a")
    finally:
        db.close()

    assert opened is not None
    assert listed.lifecycle == opened.lifecycle
    assert listed.lifecycle is not None
    assert listed.lifecycle.post_analysis == post_analysis


def test_list_runs_never_loads_a_stored_analysis(
    db: HistoryDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    """History lists every run; decoding each analysis (megabytes for a long drive) made it slow."""
    create_recording_run(db, "run-a")
    db.finalize_run("run-a", "2026-01-01T00:01:00Z")
    db.store_analysis("run-a", make_persisted_analysis(_CURRENT_ANALYSIS))
    decoded: list[str] = []
    real_loads = db_projection.safe_json_loads

    def recording_loads(value: str | None, *, context: str) -> object:
        decoded.append(context)
        return real_loads(value, context=context)

    monkeypatch.setattr(db_projection, "safe_json_loads", recording_loads)

    (listed,) = db.list_runs()

    assert listed.lifecycle is not None and listed.lifecycle.post_analysis == "ready"
    assert decoded == ["run run-a metadata", "run run-a raw_capture_manifest"]
