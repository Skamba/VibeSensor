from __future__ import annotations

from dataclasses import dataclass

import pytest
from _history_endpoint_helpers import (
    FakeHistoryDB,
    history_state,
    make_app_and_state,
    make_app_from_state,
    make_metadata,
    sample,
)
from fastapi.testclient import TestClient
from test_support.analysis import summarize_mappings


def test_delete_run_returns_deleted_status_for_safe_run() -> None:
    app, _ = make_app_and_state(language="en")

    with TestClient(app) as client:
        response = client.delete("/api/history/run-1")

    assert response.status_code == 200
    assert response.json() == {"run_id": "run-1", "status": "deleted"}


def test_delete_run_returns_404_for_not_found_reason() -> None:
    app, _ = make_app_and_state(language="en")

    with TestClient(app) as client:
        response = client.delete("/api/history/missing-run")

    assert response.status_code == 404


@pytest.mark.parametrize(
    ("reason", "detail"),
    [
        pytest.param(
            "active", "Cannot delete the active run; stop recording first", id="active-run"
        ),
        pytest.param(
            "analyzing", "Cannot delete run while analysis is in progress", id="analyzing-run"
        ),
        pytest.param("locked", "Cannot delete run at this time", id="unknown-reason"),
    ],
)
def test_delete_run_refusal_returns_409_naming_the_reason(reason: str, detail: str) -> None:
    @dataclass
    class RefusingDB(FakeHistoryDB):
        def delete_run_if_safe(self, run_id: str) -> tuple[bool, str | None]:
            if run_id == "run-1":
                return False, reason
            return False, "not_found"

    metadata = make_metadata()
    samples = [sample(i) for i in range(5)]
    analysis = summarize_mappings(metadata, samples, lang="en")
    app = make_app_from_state(history_state(RefusingDB(metadata, samples, analysis)))

    with TestClient(app) as client:
        response = client.delete("/api/history/run-1")

    assert response.status_code == 409
    assert response.json()["detail"] == detail
