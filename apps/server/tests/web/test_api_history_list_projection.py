from __future__ import annotations

from _history_endpoint_helpers import make_app_and_state, make_metadata, sample
from fastapi.testclient import TestClient
from test_support.analysis import summarize_mappings

from vibesensor.history.history_db import HistoryDB


def test_history_list_includes_degraded_raw_capture_finalize_state(history_db: HistoryDB) -> None:
    metadata = make_metadata(
        raw_capture_finalize={
            "status": "timeout",
            "queue_depth": 4,
            "error_summary": "raw capture finalize timed out",
        }
    )
    samples = [sample(i) for i in range(3)]
    analysis = summarize_mappings(metadata, samples, lang="en")
    app, _ = make_app_and_state(
        history_db, language="en", metadata=metadata, samples=samples, analysis=analysis
    )

    with TestClient(app) as client:
        payload = client.get("/api/history").json()

    run = payload["runs"][0]
    assert run["lifecycle"] == {
        "stage": "post_analysis_ready",
        "raw_capture": "degraded",
        "post_analysis": "ready",
        "report": "ready",
    }
    assert run["artifact_availability"]["raw_capture"] == "degraded"
    assert run["raw_capture_finalize"] == {
        "status": "timeout",
        "queue_depth": 4,
        "error_summary": "raw capture finalize timed out",
    }


def test_history_list_uses_nested_active_car_snapshot_name(history_db: HistoryDB) -> None:
    metadata = make_metadata(
        active_car_snapshot={
            "id": "car-1",
            "name": "Nested Track Car",
            "type": "coupe",
        }
    )
    samples = [sample(i) for i in range(3)]
    analysis = summarize_mappings(metadata, samples, lang="en")
    app, _ = make_app_and_state(
        history_db, language="en", metadata=metadata, samples=samples, analysis=analysis
    )

    with TestClient(app) as client:
        payload = client.get("/api/history").json()

    assert payload["runs"][0]["car_name"] == "Nested Track Car"
