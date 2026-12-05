from __future__ import annotations

from io import BytesIO
from typing import Literal

import pytest
from _history_endpoint_helpers import (
    make_app_and_state,
    make_status_app,
    stored_analysis,
)
from fastapi.testclient import TestClient
from pypdf import PdfReader
from test_support.history_db_sql import execute_statements
from test_support.persisted_analysis import make_persisted_analysis

from vibesensor.history.history_db import HistoryDB


def _pdf_text(body: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(body)).pages).lower()


def test_report_pdf_respects_lang_query(history_db: HistoryDB) -> None:
    app, _ = make_app_and_state(history_db, language="en")
    with TestClient(app) as client:
        en = client.get("/api/history/run-1/report.pdf", params={"lang": "en"})
        nl = client.get("/api/history/run-1/report.pdf", params={"lang": "nl"})

    assert en.content.startswith(b"%PDF")
    assert nl.content.startswith(b"%PDF")
    assert "vibesensor vibration report" in _pdf_text(en.content)
    assert "vibesensor-trillingsrapport" in _pdf_text(nl.content)


def test_report_pdf_reuses_cached_pdf_for_same_run_lang_and_analysis(history_db: HistoryDB) -> None:
    call_count = 0

    def fake_renderer(_prepared: object) -> bytes:
        nonlocal call_count
        call_count += 1
        return b"%PDF-cached"

    app, _ = make_app_and_state(history_db, language="en", pdf_renderer=fake_renderer)
    with TestClient(app) as client:
        first = client.get("/api/history/run-1/report.pdf", params={"lang": "en"})
        second = client.get("/api/history/run-1/report.pdf", params={"lang": "en"})

    assert call_count == 1
    assert first.content == second.content == b"%PDF-cached"


def test_report_pdf_is_rendered_again_after_the_run_is_analysed_again(
    history_db: HistoryDB,
) -> None:
    """A re-analysis (an analysis schema bump at startup) must not serve the old PDF."""
    call_count = 0

    def fake_renderer(_prepared: object) -> bytes:
        nonlocal call_count
        call_count += 1
        return f"%PDF-version-{call_count}".encode()

    app, _ = make_app_and_state(history_db, pdf_renderer=fake_renderer)
    analysis = stored_analysis(history_db)
    with TestClient(app) as client:
        first = client.get("/api/history/run-1/report.pdf", params={"lang": "en"})
        execute_statements(
            history_db,
            (
                "UPDATE runs SET analysis_json = json_set(analysis_json, '$._schema_version', 1) "
                "WHERE run_id = 'run-1'",
                (),
            ),
        )
        assert history_db.requeue_outdated_analyses() == ["run-1"]
        history_db.store_analysis("run-1", make_persisted_analysis(analysis))
        second = client.get("/api/history/run-1/report.pdf", params={"lang": "en"})

    assert call_count == 2
    assert (first.content, second.content) == (b"%PDF-version-1", b"%PDF-version-2")


@pytest.mark.parametrize(
    ("status", "stored_analysis", "expected_status", "expected_detail"),
    [
        ("analyzing", None, 409, "Analysis is still in progress"),
        ("error", None, 422, "Analysis failed"),
        ("complete", None, 422, "No analysis available for this run"),
        (
            "complete",
            '{"some_field": 42}',
            422,
            "Report data unavailable for this run. Re-analyze to regenerate the PDF.",
        ),
    ],
)
def test_report_pdf_status_and_analysis_errors(
    history_db: HistoryDB,
    status: Literal["analyzing", "error", "complete"],
    stored_analysis: str | None,
    expected_status: int,
    expected_detail: str,
) -> None:
    app = make_status_app(history_db, status=status, stored_analysis=stored_analysis)
    with TestClient(app) as client:
        response = client.get("/api/history/run-1/report.pdf", params={"lang": "en"})

    assert response.status_code == expected_status
    assert response.json()["detail"] == expected_detail
