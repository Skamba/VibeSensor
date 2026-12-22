from __future__ import annotations

import json
from unittest.mock import MagicMock, create_autospec

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vibesensor.cli.http_api_schema_export import export_schema
from vibesensor.history.exports import HistoryExportService
from vibesensor.history.runs import HistoryRunService
from vibesensor.report.service import HistoryReportService
from vibesensor.settings.car_settings import CarSettingsService
from vibesensor.settings.ui_preferences import UiPreferencesService


def _history_test_client() -> tuple[TestClient, MagicMock, MagicMock, MagicMock]:
    from vibesensor.web.history import create_history_routes

    run_service = create_autospec(HistoryRunService, instance=True)
    report_service = create_autospec(HistoryReportService, instance=True)
    export_service = create_autospec(HistoryExportService, instance=True)

    app = FastAPI()
    app.include_router(
        create_history_routes(
            run_service=run_service,
            report_service=report_service,
            export_service=export_service,
            car_settings=create_autospec(CarSettingsService, instance=True),
            ui_preferences=create_autospec(UiPreferencesService, instance=True),
        )
    )
    return TestClient(app), run_service, report_service, export_service


def _settings_test_client() -> tuple[TestClient, MagicMock]:
    from vibesensor.web.settings.cars import create_car_settings_routes

    settings_store = create_autospec(CarSettingsService, instance=True)

    app = FastAPI()
    app.include_router(create_car_settings_routes(settings_store))
    return TestClient(app), settings_store


@pytest.mark.parametrize("invalid_run_id", ["bad%20id", "..%5csecret"])
@pytest.mark.parametrize(
    ("method", "path_template"),
    [
        ("GET", "/api/history/{run_id}"),
        ("GET", "/api/history/{run_id}/insights"),
        ("DELETE", "/api/history/{run_id}"),
        ("GET", "/api/history/{run_id}/report.pdf"),
        ("GET", "/api/history/{run_id}/export"),
    ],
)
def test_history_routes_reject_invalid_run_ids_before_reaching_services(
    invalid_run_id: str,
    method: str,
    path_template: str,
) -> None:
    client, run_service, report_service, export_service = _history_test_client()
    path = path_template.format(run_id=invalid_run_id)

    response = client.request(method, path)

    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid run identifier"}
    run_service.get_run.assert_not_called()
    run_service.get_insights.assert_not_called()
    run_service.delete_run.assert_not_called()
    report_service.build_pdf.assert_not_called()
    export_service.build_export.assert_not_called()


def test_settings_routes_reject_invalid_car_id_in_active_car_request() -> None:
    client, settings_store = _settings_test_client()

    response = client.put("/api/settings/cars/active", json={"car_id": "bad id"})

    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid car identifier"}
    settings_store.set_active_car.assert_not_called()


@pytest.mark.parametrize(
    ("method", "path", "payload", "store_attr"),
    [
        ("PUT", "/api/settings/cars/bad%20id", {"name": "Updated"}, "update_car"),
        ("DELETE", "/api/settings/cars/bad%20id", None, "delete_car"),
    ],
)
def test_settings_routes_reject_invalid_car_path_ids_before_store_calls(
    method: str,
    path: str,
    payload: dict[str, object] | None,
    store_attr: str,
) -> None:
    client, settings_store = _settings_test_client()

    response = client.request(method, path, json=payload)

    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid car identifier"}
    settings_store.get_cars.assert_not_called()
    getattr(settings_store, store_attr).assert_not_called()


def test_export_schema_documents_invalid_identifier_responses() -> None:
    schema_dict = json.loads(export_schema())

    history_paths = [
        ("/api/history/{run_id}", "get"),
        ("/api/history/{run_id}", "delete"),
        ("/api/history/{run_id}/insights", "get"),
        ("/api/history/{run_id}/report.pdf", "get"),
        ("/api/history/{run_id}/export", "get"),
    ]
    for path, method in history_paths:
        assert schema_dict["paths"][path][method]["responses"]["400"]["description"] == (
            "Invalid run identifier."
        )

    assert (
        schema_dict["paths"]["/api/settings/cars/active"]["put"]["responses"]["400"]["description"]
        == "Invalid car identifier."
    )
    assert (
        schema_dict["paths"]["/api/settings/cars/{car_id}"]["put"]["responses"]["400"][
            "description"
        ]
        == "Invalid car identifier."
    )
    assert (
        schema_dict["paths"]["/api/settings/cars/{car_id}"]["delete"]["responses"]["400"][
            "description"
        ]
        == "Invalid car identifier or the requested deletion violates current settings constraints."
    )
