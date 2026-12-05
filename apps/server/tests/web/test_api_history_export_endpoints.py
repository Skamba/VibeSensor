from __future__ import annotations

import csv
import io
import json
import zipfile

import pytest
from _history_endpoint_helpers import make_app_and_state
from fastapi.testclient import TestClient

from vibesensor.history.exports import EXPORT_CSV_COLUMNS

_WINDOWS_CSV = "run-1_analysis_windows.csv"


@pytest.mark.parametrize("sample_count", [3, 1000])
def test_history_export_streams_zip_with_json_and_csv(sample_count: int) -> None:
    app, _ = make_app_and_state(language="en", sample_count=sample_count)
    with TestClient(app) as client:
        response = client.get("/api/history/run-1/export")

    body = response.content
    with zipfile.ZipFile(io.BytesIO(body), "r") as archive:
        names = set(archive.namelist())
        assert names == {"run-1.json", _WINDOWS_CSV}
        metadata = json.loads(archive.read("run-1.json").decode("utf-8"))
        assert metadata["run_id"] == "run-1"
        assert metadata["sample_count"] == sample_count
        reader = csv.DictReader(io.StringIO(archive.read(_WINDOWS_CSV).decode("utf-8")))
        rows = list(reader)
        assert tuple(reader.fieldnames or ()) == EXPORT_CSV_COLUMNS
        assert len(rows) == sample_count


def test_history_export_csv_nested_values_are_json() -> None:
    app, _ = make_app_and_state(language="en", sample_count=3)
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


def test_history_export_uses_streaming_response() -> None:
    app, _ = make_app_and_state(language="en", sample_count=10)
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
def test_history_endpoints_return_404_for_unknown_run(path: str, lang: str | None) -> None:
    app, _ = make_app_and_state(language="en")
    request_path = path.replace("run-1", "missing-run")
    params = None if lang is None else {"lang": lang}
    with TestClient(app) as client:
        response = client.get(request_path, params=params)

    assert response.status_code == 404
