from __future__ import annotations

import csv
import io
import json
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import pytest
from _history_endpoint_helpers import (
    history_state,
    make_app_and_state,
    make_app_from_state,
    make_metadata,
    sample,
    store_run,
)
from fastapi.testclient import TestClient
from test_support.analysis import summarize_mappings

from vibesensor.history import exports
from vibesensor.history.exports import EXPORT_BATCH_SIZE, EXPORT_CSV_COLUMNS, EXPORT_STREAM_CHUNK
from vibesensor.history.history_db import HistoryDB
from vibesensor.recording.raw_capture import RawCaptureChunk
from vibesensor.web import history_services

_WINDOWS_CSV = "run-1_analysis_windows.csv"


def test_history_export_streams_zip_with_json_and_csv(history_db: HistoryDB) -> None:
    app, _ = make_app_and_state(history_db, language="en", sample_count=3)
    with TestClient(app) as client:
        response = client.get("/api/history/run-1/export")

    body = response.content
    with zipfile.ZipFile(io.BytesIO(body), "r") as archive:
        names = set(archive.namelist())
        assert names == {"run-1.json", _WINDOWS_CSV}
        metadata = json.loads(archive.read("run-1.json").decode("utf-8"))
        assert metadata["run_id"] == "run-1"
        assert metadata["sample_count"] == 3
        reader = csv.DictReader(io.StringIO(archive.read(_WINDOWS_CSV).decode("utf-8")))
        rows = list(reader)
        assert tuple(reader.fieldnames or ()) == EXPORT_CSV_COLUMNS
        assert len(rows) == 3


def test_a_long_run_exports_every_window_and_its_whole_raw_capture(
    history_db: HistoryDB, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """More rows than one read batch, a ZIP of several stream chunks, spools on disk.

    The spools outgrow memory next to the database, never in the system temp
    directory (the Pi's RAM-backed ``/tmp``): here that directory does not exist.
    """
    row_count = EXPORT_BATCH_SIZE + 52
    metadata = make_metadata()
    samples = [sample(i % 60) for i in range(row_count)]
    store_run(
        history_db,
        metadata=metadata,
        samples=samples,
        analysis=summarize_mappings(metadata, samples[:20], lang="en"),
    )
    # Random samples do not compress: the ZIP outgrows one stream chunk.
    raw = np.random.default_rng(7).integers(-2048, 2048, size=(300_000, 3), dtype=np.int16)
    history_db.append_raw_capture_chunk(
        "run-1",
        RawCaptureChunk(
            sensor_id="aabbccddeeff",
            sample_rate_hz=800,
            t0_us=1000,
            sample_count=raw.shape[0],
            samples_i16le=raw.tobytes(order="C"),
        ),
    )
    history_db.finalize_raw_capture("run-1")
    monkeypatch.setattr(exports, "EXPORT_SPOOL_THRESHOLD", 64 * 1024)
    monkeypatch.setattr(history_services, "EXPORT_SPOOL_THRESHOLD", 64 * 1024)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "no-system-temp"))
    app = make_app_from_state(history_state(history_db))

    with TestClient(app) as client:
        response = client.get("/api/history/run-1/export")

    assert response.status_code == 200
    assert int(response.headers["content-length"]) == len(response.content)
    assert len(response.content) > EXPORT_STREAM_CHUNK
    with zipfile.ZipFile(io.BytesIO(response.content), "r") as archive:
        rows = list(csv.DictReader(io.StringIO(archive.read(_WINDOWS_CSV).decode("utf-8"))))
        details = json.loads(archive.read("run-1.json").decode("utf-8"))
        exported_raw = archive.read("raw-capture/aabbccddeeff.raw.i16le")
    assert len(rows) == row_count
    assert details["sample_count"] == row_count
    assert exported_raw == raw.tobytes(order="C")


def test_history_export_csv_nested_values_are_json(history_db: HistoryDB) -> None:
    app, _ = make_app_and_state(history_db, language="en", sample_count=3)
    with TestClient(app) as client:
        response = client.get("/api/history/run-1/export")

    body = response.content
    with zipfile.ZipFile(io.BytesIO(body), "r") as archive:
        rows = list(csv.DictReader(io.StringIO(archive.read(_WINDOWS_CSV).decode("utf-8"))))
    assert len(rows) == 3
    for row in rows:
        assert json.loads(row["top_peaks"]) == [
            {"hz": 15.0, "amp": 0.1, "vibration_strength_db": 12.0, "strength_bucket": "l2"}
        ]


def test_history_export_uses_streaming_response(history_db: HistoryDB) -> None:
    app, _ = make_app_and_state(history_db, language="en", sample_count=10)
    with TestClient(app) as client:
        response = client.get("/api/history/run-1/export")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == 'attachment; filename="run-1.zip"'
    assert int(response.headers["content-length"]) == len(response.content)


@pytest.mark.parametrize(
    ("path", "lang"),
    [
        ("/api/history/run-1/insights", None),
        ("/api/history/run-1/report.pdf", "en"),
        ("/api/history/run-1/export", None),
    ],
)
def test_history_endpoints_return_404_for_unknown_run(
    history_db: HistoryDB, path: str, lang: str | None
) -> None:
    app, _ = make_app_and_state(history_db, language="en")
    request_path = path.replace("run-1", "missing-run")
    params = None if lang is None else {"lang": lang}
    with TestClient(app) as client:
        response = client.get(request_path, params=params)

    assert response.status_code == 404
