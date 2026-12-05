from __future__ import annotations

import csv
import io
import json
import zipfile
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from fastapi import FastAPI
from test_support.analysis import summarize_mappings, summarize_sensor_frames
from test_support.history_db_lifecycle import (
    create_analyzing_run,
    create_completed_run,
    create_error_run,
)
from test_support.history_db_sql import execute_statements
from test_support.persisted_analysis import make_persisted_analysis
from test_support.web_state import FakeState

from vibesensor.history.history_db import HistoryDB
from vibesensor.recording.run_metadata import (
    run_metadata_from_mapping,
)
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sensor_frame import SensorFrame
from vibesensor.recording.sensor_frame_fields import sensor_frame_from_mapping
from vibesensor.report.pdf import render_report_pdf
from vibesensor.report.service import HistoryReportService, PdfRendererFn
from vibesensor.report.view_model import ReportView
from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.persisted_analysis import PersistedAnalysis
from vibesensor.web.router import create_router

_WINDOWS_CSV = "run-1_analysis_windows.csv"


def _real_pdf_renderer(view: ReportView) -> bytes:
    """Default test renderer: the real ReportLab renderer."""
    return render_report_pdf(view)


def make_metadata(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "run_id": "run-1",
        "start_time_utc": "2026-01-01T00:00:00Z",
        "end_time_utc": "2026-01-01T00:00:20Z",
        "sensor_model": "ADXL345",
        "raw_sample_rate_hz": 800,
        "feature_interval_s": 1.0,
        "language": "en",
    }
    base.update(overrides)
    return base


def sample(i: int) -> dict[str, Any]:
    return {
        "record_type": "sample",
        "run_id": "run-1",
        "timestamp_utc": f"2026-01-01T00:00:{i:02d}Z",
        "t_s": float(i),
        "sensor_id": "aabbccddeeff",
        "sensor_name": "front-left wheel",
        "speed_kmh": 60.0 + i,
        "accel_x_g": 0.02,
        "accel_y_g": 0.02,
        "accel_z_g": 0.02,
        "dominant_freq_hz": 15.0,
        "dominant_axis": "x",
        "top_peaks": [
            {
                "hz": 15.0,
                "amp": 0.1,
                "vibration_strength_db": 12.0,
                "strength_bucket": "l2",
            },
        ],
        "vibration_strength_db": 12.0,
        "strength_bucket": "l2",
    }


def _coerce_metadata(metadata: dict[str, Any] | RunMetadata) -> RunMetadata:
    return metadata if isinstance(metadata, RunMetadata) else run_metadata_from_mapping(metadata)


def _coerce_analysis(
    metadata: RunMetadata,
    samples: list[dict[str, Any] | SensorFrame],
    analysis: dict[str, Any] | AnalysisSummary | PersistedAnalysis,
) -> PersistedAnalysis:
    if isinstance(analysis, PersistedAnalysis):
        return analysis
    if {"findings", "top_causes", "warnings"}.issubset(analysis):
        return make_persisted_analysis(cast(AnalysisSummary, analysis))
    baseline = summarize_sensor_frames(
        metadata,
        [
            row if isinstance(row, SensorFrame) else sensor_frame_from_mapping(row)
            for row in samples
        ],
        lang=metadata.language or "en",
    )
    baseline.update(analysis)
    return make_persisted_analysis(cast(AnalysisSummary, baseline))


def store_run(
    history_db: HistoryDB,
    *,
    metadata: dict[str, Any] | RunMetadata,
    samples: list[dict[str, Any] | SensorFrame],
    analysis: dict[str, Any] | AnalysisSummary | PersistedAnalysis,
) -> None:
    """Store ``run-1`` as a finished recording leaves it: samples, then its analysis."""
    run_metadata = _coerce_metadata(metadata)
    history_db.create_run("run-1", run_metadata.start_time_utc, run_metadata)
    history_db.append_samples(
        "run-1",
        [
            row if isinstance(row, SensorFrame) else sensor_frame_from_mapping(row)
            for row in samples
        ],
    )
    history_db.finalize_run(
        "run-1", run_metadata.end_time_utc or run_metadata.start_time_utc, metadata=run_metadata
    )
    history_db.store_analysis("run-1", _coerce_analysis(run_metadata, samples, analysis))


@dataclass
class FakeLiveWs:
    selected_updates: list[str | None] = field(default_factory=list)

    def add(self, websocket, selected_sensor_id: str | None, *, on_drop) -> None:
        self.selected_updates.append(selected_sensor_id)

    def remove(self, websocket) -> None:
        return None

    def select(self, websocket, sensor_id: str | None) -> None:
        self.selected_updates.append(sensor_id)


def history_state(
    history_db: HistoryDB,
    ws_broadcaster: FakeLiveWs | None = None,
    *,
    pdf_renderer: PdfRendererFn = _real_pdf_renderer,
) -> FakeState:
    """The shared web state over *history_db*, rendering PDFs with *pdf_renderer*."""
    return FakeState(
        history_db=history_db,
        ws_broadcaster=ws_broadcaster if ws_broadcaster is not None else FakeLiveWs(),
        report_service=HistoryReportService(history_db, pdf_renderer=pdf_renderer),
    )


def make_app_from_state(state: FakeState) -> FastAPI:
    app = FastAPI()
    app.include_router(create_router(state))
    return app


def make_app_and_state(
    history_db: HistoryDB,
    language: str = "en",
    sample_count: int = 20,
    *,
    metadata: dict[str, Any] | None = None,
    samples: list[dict[str, Any]] | None = None,
    analysis: dict[str, Any] | None = None,
    pdf_renderer: PdfRendererFn = _real_pdf_renderer,
) -> tuple[FastAPI, FakeState]:
    """The router over *history_db* holding ``run-1``, complete with *analysis*.

    By default the run has *sample_count* rows and the analysis computed from them.
    """
    metadata = metadata or make_metadata(language=language)
    samples = samples or [sample(i) for i in range(sample_count)]
    analysis = analysis or summarize_mappings(metadata, samples, lang=language)
    store_run(history_db, metadata=metadata, samples=samples, analysis=analysis)
    state = history_state(history_db, pdf_renderer=pdf_renderer)
    return make_app_from_state(state), state


def stored_analysis(history_db: HistoryDB, run_id: str = "run-1") -> dict[str, Any]:
    """The analysis stored for *run_id*, as the database holds it."""
    run = history_db.get_run(run_id)
    assert run is not None and run.analysis is not None, f"no analysis stored for {run_id}"
    return dict(run.analysis.payload)


def make_status_app(
    history_db: HistoryDB,
    *,
    status: Literal["analyzing", "error", "complete"],
    stored_analysis: str | None = None,
) -> FastAPI:
    """The router over *history_db* holding ``run-1`` in *status*.

    An ``error`` run failed with "Analysis failed". A ``complete`` run keeps
    *stored_analysis* as its stored analysis text (``None``: none at all), as a
    damaged row would.
    """
    if status == "analyzing":
        create_analyzing_run(history_db, "run-1")
    elif status == "error":
        create_error_run(history_db, "run-1", error_message="Analysis failed")
    else:
        create_completed_run(history_db, "run-1")
        execute_statements(
            history_db,
            ("UPDATE runs SET analysis_json = ? WHERE run_id = 'run-1'", (stored_analysis,)),
        )
    return make_app_from_state(history_state(history_db))


def read_export_archive(body: bytes) -> tuple[set[str], dict[str, Any], list[dict[str, str]]]:
    with zipfile.ZipFile(io.BytesIO(body), "r") as archive:
        names = set(archive.namelist())
        metadata = json.loads(archive.read("run-1.json").decode("utf-8"))
        rows = list(csv.DictReader(io.StringIO(archive.read(_WINDOWS_CSV).decode("utf-8"))))
    return names, metadata, rows
