"""Malformed request bodies are client errors (422), never a server failure."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vibesensor.web.error_boundary import install_http_exception_handlers
from vibesensor.web.router import create_router


@pytest.fixture
def client(fake_state):
    created = fake_state.car_settings.add_car({"name": "Active"})
    fake_state.car_settings.set_active_car(created.cars[0]["id"])
    app = FastAPI()
    install_http_exception_handlers(app)
    app.include_router(create_router(fake_state))
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


# Python's json.dumps writes NaN and Infinity unless told not to, so ordinary
# clients can send them; the 422 body must still be valid JSON.
@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("put", "/api/settings/analysis", '{"tire_width_mm": NaN}'),
        ("put", "/api/settings/analysis", '{"tire_deflection_factor": Infinity}'),
        ("put", "/api/settings/speed-source", '{"manual_speed_kph": Infinity}'),
        ("put", "/api/settings/speed-source", '{"stale_timeout_s": NaN}'),
        ("post", "/api/system/browser-clock", '{"epoch_ms": NaN}'),
        ("post", "/api/settings/cars", '{"name": "x", "engine_profile": {"cylinders": NaN}}'),
    ],
)
def test_non_finite_numbers_are_rejected_with_422(client, method, path, body) -> None:
    response = client.request(
        method, path, content=body, headers={"content-type": "application/json"}
    )

    assert response.status_code == 422, response.text
    errors = response.json()["detail"]
    assert errors and all("loc" in error for error in errors)


def test_a_browser_clock_past_any_real_date_is_rejected(client) -> None:
    response = client.post("/api/system/browser-clock", json={"epoch_ms": 10**400})

    assert response.status_code == 422


# A JSON string may hold a lone surrogate ("\ud800"); the request is refused,
# and the 422 body that echoes it must still be writable as UTF-8.
@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("post", "/api/settings/cars", '{"name": "Golf \\ud800"}'),
        ("put", "/api/settings/cars/{car_id}", '{"name": "Golf \\udfff"}'),
        ("put", "/api/settings/cars/{car_id}", '{"variant": "GTI \\ud83d"}'),
        ("put", "/api/settings/speed-source", '{"obd_device_name": "OBDII \\ud800"}'),
    ],
)
def test_text_with_a_lone_surrogate_is_rejected_with_422(
    client, fake_state, method, path, body
) -> None:
    before = fake_state.car_settings.get_cars()
    car_id = before.cars[0]["id"]

    response = client.request(
        method,
        path.format(car_id=car_id),
        content=body,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422, response.text
    errors = response.json()["detail"]
    assert errors and all("loc" in error for error in errors)
    assert fake_state.car_settings.get_cars() == before
