"""Stored-run report delivery: the history service (cached, per language) and the CLI."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_support.analysis import run_analysis
from test_support.core import ALL_WHEEL_SENSORS
from test_support.history_db_lifecycle import (
    build_history_db,
    create_analyzing_run,
    create_completed_run,
)
from test_support.pdf import extract_pdf_text
from test_support.synthetic_samples import make_fault_samples

from vibesensor.cli.report import main
from vibesensor.common.exceptions import AnalysisNotReadyError
from vibesensor.report.i18n import tr
from vibesensor.report.pdf import render_report_pdf
from vibesensor.report.service import HistoryReportService
from vibesensor.report.view_model import ReportView
from vibesensor.settings.services import build_settings_services


def _stored_db(
    tmp_path: Path, *, speed_unit: str | None = None, time_zone: str | None = None
) -> Path:
    db = build_history_db(tmp_path)
    analysis = run_analysis(
        make_fault_samples(fault_sensor="front-left", sensors=ALL_WHEEL_SENSORS)
    )
    analysis["run_id"] = "run-1"
    create_completed_run(db, "run-1", analysis=analysis)
    create_analyzing_run(db, "run-busy")
    # An analysis stored before the report's diagnosis section existed.
    undiagnosed = {key: value for key, value in analysis.items() if key != "diagnosis"}
    undiagnosed["run_id"] = "run-undiagnosed"
    create_completed_run(db, "run-undiagnosed", analysis=undiagnosed)
    # The settings as the UI stores them.
    preferences = build_settings_services(db.settings_store()).ui_preferences
    if speed_unit is not None:
        preferences.set_speed_unit(speed_unit)
    if time_zone is not None:
        preferences.set_time_zone(time_zone)
    db.close()
    return tmp_path / "history.db"


@pytest.mark.asyncio
async def test_service_renders_requested_language_unit_and_zone_cached_per_each(
    tmp_path: Path,
) -> None:
    db = build_history_db(_stored_db(tmp_path).parent)
    rendered: list[tuple[str, str]] = []
    speed_unit = ["kmh"]
    time_zone: list[str | None] = [None]

    def renderer(view: ReportView) -> bytes:
        date = next(
            fact.value for fact in view.header if fact.label == tr(view.lang, "HEADER_DATE")
        )
        rendered.append((view.lang, date))
        return render_report_pdf(view)

    service = HistoryReportService(
        db,
        pdf_renderer=renderer,
        speed_unit=lambda: speed_unit[0],
        time_zone=lambda: time_zone[0],
    )
    try:
        nl = await service.build_pdf("run-1", "nl")
        again = await service.build_pdf("run-1", "nl")
        en = await service.build_pdf("run-1", "en")
        speed_unit[0] = "mps"
        en_mps = await service.build_pdf("run-1", "en")
        # The browser reports another zone: the run's times re-render in it.
        time_zone[0] = "Asia/Tokyo"
        en_tokyo = await service.build_pdf("run-1", "en")
        with pytest.raises(AnalysisNotReadyError):
            await service.build_pdf("run-busy", "en")
        with pytest.raises(AnalysisNotReadyError, match="Report data unavailable"):
            await service.build_pdf("run-undiagnosed", "en")
    finally:
        db.close()

    assert [lang for lang, _date in rendered] == ["nl", "en", "en", "en"]
    # Started 2026-01-01 00:00 UTC (no zone stored with the run): 09:00 in Tokyo.
    assert rendered[2][1].startswith("2026-01-01 00:00")
    assert rendered[3][1].startswith("2026-01-01 09:00")
    assert nl.content == again.content
    assert nl.filename == "run-1_report.pdf"
    assert "Waarschijnlijke oorzaak" in extract_pdf_text(nl.content)
    assert "Likely cause" in extract_pdf_text(en.content)
    assert "km/h" in extract_pdf_text(en.content)
    # Switching the unit setting re-renders the report with every speed in m/s.
    assert "m/s" in extract_pdf_text(en_mps.content)
    assert "km/h" not in extract_pdf_text(en_mps.content)
    assert "2026-01-01 09:00" in extract_pdf_text(en_tokyo.content)


def test_cli_renders_a_stored_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db_path = _stored_db(tmp_path)
    out = tmp_path / "out" / "report.pdf"

    assert main([str(db_path), "run-1", "--lang", "nl", "--output", str(out)]) == 0

    assert "wrote report" in capsys.readouterr().out
    assert "Voor de werkplaats" in extract_pdf_text(out.read_bytes())


def test_cli_renders_in_the_stored_speed_unit_and_time_zone(tmp_path: Path) -> None:
    """The same report History downloads, not one in km/h and the run's own offset."""
    db_path = _stored_db(tmp_path, speed_unit="mps", time_zone="Asia/Tokyo")
    out = tmp_path / "report.pdf"

    assert main([str(db_path), "run-1", "--lang", "en", "--output", str(out)]) == 0

    text = extract_pdf_text(out.read_bytes())
    assert "m/s" in text
    assert "km/h" not in text
    # Started 2026-01-01 00:00 UTC: 09:00 in Tokyo.
    assert "2026-01-01 09:00" in text


def test_cli_rejects_an_unreadable_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "history.db"
    db_path.write_bytes(b"not a database, " * 64)

    assert main([str(db_path), "run-1"]) == 1
    assert f"cannot open history database {db_path}" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("run_id", "message"),
    [
        ("missing", "not found"),
        ("run-busy", "still in progress"),
        ("run-undiagnosed", "Report data unavailable for this run. Re-analyze"),
    ],
)
def test_cli_reports_unknown_or_unfinished_runs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    run_id: str,
    message: str,
) -> None:
    db_path = _stored_db(tmp_path)

    assert main([str(db_path), run_id]) == 1
    assert message in capsys.readouterr().err


def test_cli_rejects_a_missing_database(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path / "nope.db"), "run-1"]) == 1
    assert "history database not found" in capsys.readouterr().err
