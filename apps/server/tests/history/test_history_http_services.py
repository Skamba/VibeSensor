"""History services over a real ``HistoryDB``: delete, report, projection and export."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from dataclasses import dataclass
from typing import cast

import pytest
from test_support.analysis import run_analysis
from test_support.history_db_lifecycle import create_completed_run, create_recording_run
from test_support.report_helpers import minimal_summary
from test_support.report_record_builders import report_sample

from vibesensor.common.exceptions import AnalysisNotReadyError
from vibesensor.domain.car import CarSnapshot
from vibesensor.history.exports import EXPORT_CSV_COLUMNS, HistoryExportService
from vibesensor.history.history_db import HistoryDB
from vibesensor.history.runs import HistoryRunService
from vibesensor.recording.sensor_frame_fields import sensor_frame_from_mapping
from vibesensor.report.service import HistoryReportService
from vibesensor.report.view_model import ReportView
from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.run_context_warning import (
    WARNING_CODE_CAR_SETTINGS_CHANGED,
    WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
)
from vibesensor.web.history_services import (
    ProjectedHistoryExportService,
    ProjectedHistoryRunService,
)

_WINDOWS_CSV = "run-1_analysis_windows.csv"


@dataclass
class _SettingsStoreStub:
    active_car: CarSnapshot | None

    def active_car_snapshot(self) -> CarSnapshot | None:
        return self.active_car


def _projectable_analysis(**overrides: object) -> dict[str, object]:
    summary = run_analysis(
        [
            report_sample(
                0,
                speed_kmh=55.0,
                dominant_freq_hz=15.0,
                peak_amp_g=0.12,
            ),
            report_sample(
                1,
                speed_kmh=65.0,
                dominant_freq_hz=15.0,
                peak_amp_g=0.14,
            ),
        ],
    )
    summary.update(overrides)
    return cast(dict[str, object], summary)


def _projected_run_service(
    db: HistoryDB,
    analysis: dict[str, object],
    *,
    active_car: CarSnapshot | None = None,
) -> ProjectedHistoryRunService:
    """The service over *db* holding ``run-1``, complete with *analysis*."""
    create_completed_run(db, "run-1", analysis=cast(AnalysisSummary, analysis))
    service = HistoryRunService(db)
    if active_car is None:
        return ProjectedHistoryRunService(service)
    return ProjectedHistoryRunService(
        service,
        current_car_reader=_SettingsStoreStub(active_car=active_car),
    )


@pytest.mark.asyncio
async def test_delete_service_uses_delete_reason_mapping(db: HistoryDB) -> None:
    create_recording_run(db, "run-1")

    with pytest.raises(AnalysisNotReadyError, match="Cannot delete the active run"):
        await HistoryRunService(db).delete_run("run-1")


@pytest.mark.asyncio
async def test_report_service_keeps_persisted_summary_immutable(db: HistoryDB) -> None:
    persisted_analysis = cast(
        AnalysisSummary,
        minimal_summary(
            lang="en",
            warnings=[
                {
                    "code": WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
                    "severity": "warn",
                    "applies_to": "order_analysis",
                    "title": "Persisted warning",
                }
            ],
            metadata={
                "run_id": "run-1",
                "active_car_snapshot": {"id": "car-a", "name": "Track Car", "type": "coupe"},
            },
        ),
    )
    create_completed_run(db, "run-1", analysis=persisted_analysis)
    views: list[ReportView] = []

    def renderer(view: ReportView) -> bytes:
        views.append(view)
        return b"%PDF"

    pdf = await HistoryReportService(db, pdf_renderer=renderer).build_pdf("run-1", "en")

    assert pdf.filename == "run-1_report.pdf"
    stored = db.get_run("run-1")
    assert stored is not None and stored.analysis is not None
    assert [warning["code"] for warning in stored.analysis["warnings"]] == [
        WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
    ]
    assert views[0].quality.warnings
    assert not views[0].quality.all_passed


@pytest.mark.asyncio
async def test_projected_run_service_adds_current_context_overlay_explicitly(db: HistoryDB) -> None:
    metadata = {
        "analysis_settings_snapshot": {
            "tire_width_mm": 245.0,
            "tire_aspect_pct": 40.0,
            "rim_in": 19.0,
        },
        "active_car_snapshot": {
            "id": "car-a",
            "name": "Track Car",
            "type": "coupe",
        },
        "incomplete_for_order_analysis": True,
    }
    persisted_analysis = cast(
        AnalysisSummary,
        run_analysis(
            [
                report_sample(
                    0,
                    speed_kmh=55.0,
                    dominant_freq_hz=15.0,
                    peak_amp_g=0.12,
                ),
                report_sample(
                    1,
                    speed_kmh=65.0,
                    dominant_freq_hz=15.0,
                    peak_amp_g=0.14,
                ),
            ],
            metadata=metadata,
            lang="en",
        ),
    )
    service = _projected_run_service(
        db,
        cast(dict[str, object], persisted_analysis),
        active_car=CarSnapshot(
            car_id="car-b",
            name="Daily Car",
            car_type="wagon",
            aspects={"tire_width_mm": 225.0},
        ),
    )

    payload = await service.get_insights("run-1", requested_lang="en")

    assert payload is not None
    assert [
        warning["code"]
        for warning in payload["warnings"]
        if warning["applies_to"] != "run_suitability"
    ] == [
        WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
        WARNING_CODE_CAR_SETTINGS_CHANGED,
    ]


@pytest.mark.asyncio
async def test_projected_run_service_projects_persisted_summary_through_domain(
    db: HistoryDB,
) -> None:
    finding = {
        "finding_id": "F001",
        "suspected_source": "wheel/tire",
        "strongest_location": "front-left",
        "strongest_speed_band": "50-80 km/h",
        "confidence": 0.71,
        "evidence_metrics": {"vibration_strength_db": 21.0},
    }
    service = _projected_run_service(
        db,
        _projectable_analysis(
            lang="en",
            findings=[finding],
            top_causes=[finding],
            run_suitability=[],
            most_likely_origin={},
        ),
    )

    run = await service.get_run("run-1")

    analysis = run.analysis
    assert analysis is not None
    assert analysis["top_causes"][0]["finding_id"] == "F001"
    assert analysis["most_likely_origin"]["suspected_source"] == "wheel/tire"


@pytest.mark.asyncio
async def test_projected_run_service_drops_persisted_origin_without_primary_finding(
    db: HistoryDB,
) -> None:
    service = _projected_run_service(
        db,
        _projectable_analysis(
            lang="en",
            findings=[],
            top_causes=[],
            run_suitability=[],
            most_likely_origin={
                "location": "rear left",
                "suspected_source": "wheel/tire",
                "weak_spatial_separation": True,
            },
        ),
    )

    run = await service.get_run("run-1")

    analysis = run.analysis
    assert analysis is not None
    # The origin analysis writes when it ranked no finding, not the stale one.
    assert analysis["most_likely_origin"]["location"] == "unknown"
    assert analysis["most_likely_origin"]["suspected_source"] == "unknown"
    assert analysis["most_likely_origin"]["explanation"] == {
        "_i18n_key": "ORIGIN_NO_RANKED_FINDING_AVAILABLE"
    }


@pytest.mark.asyncio
async def test_export_archive_builder_creates_csv_and_json_entries(db: HistoryDB) -> None:
    create_completed_run(
        db,
        "run-1",
        analysis=cast(AnalysisSummary, {"score": 1, "_internal": "secret"}),
        samples=[
            sensor_frame_from_mapping(
                {"run_id": "run-1", "t_s": 1.0, "location": "front_left_wheel", "custom": "x"}
            )
        ],
    )
    service = ProjectedHistoryExportService(HistoryExportService(db))

    export = await service.build_export("run-1")
    body = b"".join(export.iter_bytes())

    with zipfile.ZipFile(io.BytesIO(body), "r") as archive:
        assert set(archive.namelist()) == {"run-1.json", _WINDOWS_CSV}
        exported = json.loads(archive.read("run-1.json").decode("utf-8"))
        reader = csv.DictReader(io.StringIO(archive.read(_WINDOWS_CSV).decode("utf-8")))
        rows = list(reader)

    # Internal (``_``) analysis fields stay out of the export.
    assert exported["analysis"] == {"score": 1}
    # A field outside the export columns ("custom") is dropped, not appended.
    assert tuple(reader.fieldnames or ()) == EXPORT_CSV_COLUMNS
    assert [(row["t_s"], row["location"]) for row in rows] == [("1.0", "front_left_wheel")]
