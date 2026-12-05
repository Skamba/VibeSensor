from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from _history_endpoint_helpers import history_state, make_app_from_state
from fastapi.testclient import TestClient
from test_support.history_db_lifecycle import (
    create_analyzing_run,
    create_completed_run,
    create_recording_run,
)

from vibesensor.history.history_db import HistoryDB
from vibesensor.recording.raw_capture import RawCaptureChunk


def _client(history_db: HistoryDB) -> TestClient:
    return TestClient(make_app_from_state(history_state(history_db)))


def test_deleting_a_finished_run_removes_it_and_its_raw_capture(
    tmp_path: Path, history_db: HistoryDB
) -> None:
    create_recording_run(history_db, "run-1")
    history_db.append_raw_capture_chunk(
        "run-1",
        RawCaptureChunk(
            sensor_id="sensor-a",
            sample_rate_hz=800,
            t0_us=1000,
            sample_count=1,
            samples_i16le=np.asarray([[1, 2, 3]], dtype=np.int16).tobytes(order="C"),
        ),
    )
    history_db.finalize_raw_capture("run-1")
    history_db.finalize_run("run-1", "2026-01-01T00:01:00Z")
    history_db.store_analysis_error("run-1", "failed")
    create_completed_run(history_db, "run-kept")
    raw_dir = tmp_path / "raw-runs" / "run-1"
    assert raw_dir.is_dir()

    with _client(history_db) as client:
        response = client.delete("/api/history/run-1")
        listed = [run["run_id"] for run in client.get("/api/history").json()["runs"]]
        detail = client.get("/api/history/run-1")

    assert response.status_code == 200
    assert response.json() == {"run_id": "run-1", "status": "deleted"}
    assert listed == ["run-kept"]
    assert detail.status_code == 404
    assert not raw_dir.exists()


def test_deleting_an_unknown_run_is_a_404(history_db: HistoryDB) -> None:
    create_completed_run(history_db, "run-1")

    with _client(history_db) as client:
        response = client.delete("/api/history/missing-run")

    assert response.status_code == 404
    assert response.json()["detail"] == "Run not found"
    assert [run.run_id for run in history_db.list_runs()] == ["run-1"]


@pytest.mark.parametrize(
    ("create_run", "status", "detail"),
    [
        pytest.param(
            create_recording_run,
            "recording",
            "Cannot delete the active run; stop recording first",
            id="recording-run",
        ),
        pytest.param(
            create_analyzing_run,
            "analyzing",
            "Cannot delete run while analysis is in progress",
            id="analyzing-run",
        ),
    ],
)
def test_a_run_still_recording_or_analyzing_is_kept_with_a_409(
    history_db: HistoryDB, create_run, status: str, detail: str
) -> None:
    create_run(history_db, "run-1")

    with _client(history_db) as client:
        response = client.delete("/api/history/run-1")
        kept = client.get("/api/history/run-1")

    assert response.status_code == 409
    assert response.json()["detail"] == detail
    assert kept.status_code == 200
    assert kept.json()["status"] == status
