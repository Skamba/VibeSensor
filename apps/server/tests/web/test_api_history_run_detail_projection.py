from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
import pytest
from _history_endpoint_helpers import (
    FakeHistoryDB,
    history_state,
    make_app_and_state,
    make_app_from_state,
    make_metadata,
    make_status_app,
    sample,
)
from fastapi.testclient import TestClient
from test_support.analysis import summarize_mappings
from test_support.history_db_lifecycle import create_recording_run
from test_support.persisted_analysis import make_persisted_analysis

from vibesensor.history.history_db import HistoryDB
from vibesensor.history.records import StoredHistoryRun
from vibesensor.recording.raw_capture import RawCaptureChunk, RawCaptureLossStats


def test_history_run_includes_sample_count() -> None:
    metadata = make_metadata()
    samples = [sample(i) for i in range(3)]
    analysis = summarize_mappings(metadata, samples, lang="en")
    app, _ = make_app_and_state(
        language="en", metadata=metadata, samples=samples, analysis=analysis
    )

    with TestClient(app) as client:
        response = client.get("/api/history/run-1")

    assert response.json()["sample_count"] == 3


def test_history_run_detail_includes_raw_capture_quality(history_db: HistoryDB) -> None:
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
    history_db.finalize_raw_capture(
        "run-1",
        sensor_losses={"sensor-a": RawCaptureLossStats(queue_overflow_chunk_count=120)},
    )
    history_db.finalize_run("run-1", "2026-01-01T00:01:00Z")
    history_db.store_analysis_error("run-1", "failed")
    app = make_app_from_state(history_state(history_db))

    with TestClient(app) as client:
        response = client.get("/api/history/run-1")

    payload = response.json()
    assert payload["artifact_availability"]["raw_capture"] == "available"
    quality = payload["raw_capture_quality"]
    assert quality["severity"] == "fatal"
    assert quality["reason"] == "raw_capture_queue_overflow_fatal"
    assert quality["queue_overflow_chunk_count"] == 120


def test_history_run_detail_includes_degraded_raw_capture_finalize_state() -> None:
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
        language="en", metadata=metadata, samples=samples, analysis=analysis
    )

    with TestClient(app) as client:
        payload = client.get("/api/history/run-1").json()

    assert payload["lifecycle"] == {
        "stage": "post_analysis_ready",
        "raw_capture": "degraded",
        "post_analysis": "ready",
        "report": "ready",
    }
    assert payload["artifact_availability"]["raw_capture"] == "degraded"
    assert payload["raw_capture_finalize"] == {
        "status": "timeout",
        "queue_depth": 4,
        "error_summary": "raw capture finalize timed out",
    }


def test_history_run_detail_exposes_finalization_stage_metadata() -> None:
    metadata = make_metadata(
        finalization_stages=[
            {
                "stage_name": "FinalizeRawCaptureStage",
                "status": "degraded",
                "duration_ms": 7,
                "warnings": ["raw capture finalize timed out"],
                "diagnostic_context": {
                    "raw_capture_status": "timeout",
                    "queue_depth": 4,
                },
            },
            {
                "stage_name": "ResolvePostAnalysisCandidateStage",
                "status": "skipped",
                "duration_ms": 0,
                "diagnostic_context": {"reason": "raw_capture_finalize_unsettled"},
            },
        ]
    )
    samples = [sample(i) for i in range(3)]
    analysis = summarize_mappings(metadata, samples, lang="en")
    app, _ = make_app_and_state(
        language="en", metadata=metadata, samples=samples, analysis=analysis
    )

    with TestClient(app) as client:
        payload = client.get("/api/history/run-1").json()

    assert "finalization_stages" not in payload["metadata"]
    assert payload["finalization_stages"] == [
        {
            "stage_name": "FinalizeRawCaptureStage",
            "status": "degraded",
            "duration_ms": 7,
            "warnings": ["raw capture finalize timed out"],
            "diagnostic_context": {
                "raw_capture_status": "timeout",
                "queue_depth": 4,
            },
        },
        {
            "stage_name": "ResolvePostAnalysisCandidateStage",
            "status": "skipped",
            "duration_ms": 0,
            "diagnostic_context": {"reason": "raw_capture_finalize_unsettled"},
        },
    ]


def test_history_run_projects_canonical_nested_run_context() -> None:
    metadata = make_metadata(
        analysis_settings_snapshot={
            "tire_width_mm": 275.0,
            "tire_aspect_pct": 35.0,
            "rim_in": 20.0,
            "final_drive_ratio": 3.15,
            "current_gear_ratio": 0.91,
        },
        active_car_snapshot={
            "id": "car-1",
            "name": "Nested Track Car",
            "type": "hatchback",
        },
    )
    samples = [sample(i) for i in range(3)]
    analysis = summarize_mappings(metadata, samples, lang="en")
    app, _ = make_app_and_state(
        language="en", metadata=metadata, samples=samples, analysis=analysis
    )

    with TestClient(app) as client:
        payload = client.get("/api/history/run-1").json()

    projected_metadata = payload["metadata"]
    assert projected_metadata["active_car_snapshot"]["name"] == "Nested Track Car"
    assert projected_metadata["active_car_snapshot"]["type"] == "hatchback"
    assert projected_metadata["active_car_snapshot"]["id"] == "car-1"
    assert "aspects" not in projected_metadata["active_car_snapshot"]
    assert float(
        projected_metadata["analysis_settings_snapshot"]["tire_width_mm"]
    ) == pytest.approx(275.0)
    assert float(
        projected_metadata["analysis_settings_snapshot"]["tire_aspect_pct"]
    ) == pytest.approx(35.0)
    assert float(projected_metadata["analysis_settings_snapshot"]["rim_in"]) == pytest.approx(20.0)
    assert "reference_context" not in projected_metadata
    assert "tire_circumference_m" not in projected_metadata


def test_history_run_includes_error_message_for_error_status(history_db: HistoryDB) -> None:
    app = make_status_app(history_db, status="error")

    with TestClient(app) as client:
        response = client.get("/api/history/run-1")

    assert response.json()["error_message"] == "Analysis failed"


def test_history_run_strips_internal_analysis_fields() -> None:
    @dataclass
    class InternalFieldDB(FakeHistoryDB):
        def get_run(self, run_id: str) -> StoredHistoryRun | None:
            if run_id != "run-1":
                return None
            result = super().get_run(run_id)
            assert result is not None
            analysis = dict(result.analysis.payload if result.analysis is not None else {})
            analysis["_internal_secret"] = "should-not-appear"
            analysis["_report_template_data"] = {"lang": "en"}
            return replace(result, analysis=make_persisted_analysis(analysis))

    metadata = make_metadata()
    samples = [sample(0)]
    app = make_app_from_state(history_state(InternalFieldDB(metadata, samples, {})))

    with TestClient(app) as client:
        response = client.get("/api/history/run-1")

    result = response.json()
    assert {"run_id", "status", "sample_count", "metadata", "analysis"}.issubset(result.keys())
    assert result.get("error_message") is None
    analysis = result.get("analysis", {})
    assert "_internal_secret" not in analysis
    assert "_report_template_data" not in analysis


def test_history_run_preserves_missing_optional_analysis_fields() -> None:
    """A field the stored analysis lacks (or holds as null) is left out, not sent as null."""
    metadata = make_metadata()
    samples = [sample(0)]
    analysis = summarize_mappings(metadata, samples, lang="en")
    analysis.pop("analysis_metadata", None)
    app = make_app_from_state(history_state(FakeHistoryDB(metadata, samples, analysis)))

    with TestClient(app) as client:
        response = client.get("/api/history/run-1")

    payload = response.json()["analysis"]
    assert set(payload) == {key for key, value in analysis.items() if value is not None}
    assert [finding["finding_id"] for finding in payload["findings"]] == [
        finding["finding_id"] for finding in analysis["findings"]
    ]
