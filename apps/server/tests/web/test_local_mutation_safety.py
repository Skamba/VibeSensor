from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from test_support.routes import iter_api_routes

from vibesensor.web.middleware import install_local_mutation_safety_middleware
from vibesensor.web.router import create_router

_UNSAFE_METHODS = {"DELETE", "PATCH", "POST", "PUT"}


def _test_client(base_url: str = "http://vibesensor.local") -> TestClient:
    app = FastAPI()
    install_local_mutation_safety_middleware(app)

    @app.get("/state")
    async def read_state() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/state")
    async def mutate_state() -> dict[str, bool]:
        return {"ok": True}

    @app.put("/state")
    async def replace_state() -> dict[str, bool]:
        return {"ok": True}

    @app.patch("/state")
    async def patch_state() -> dict[str, bool]:
        return {"ok": True}

    @app.delete("/state")
    async def delete_state() -> dict[str, bool]:
        return {"ok": True}

    return TestClient(app, base_url=base_url)


@pytest.mark.parametrize("method", sorted(_UNSAFE_METHODS))
def test_local_mutation_safety_blocks_cross_origin_browser_mutations(method: str) -> None:
    with _test_client() as client:
        response = client.request(method, "/state", headers={"Origin": "http://evil.local"})

    assert response.status_code == 403
    assert response.json() == {
        "detail": "Mutating local API requests must be same-origin.",
    }


@pytest.mark.parametrize(
    ("header_name", "header_value"),
    [
        ("Origin", "http://vibesensor.local"),
        ("Referer", "http://vibesensor.local/settings"),
    ],
)
def test_local_mutation_safety_allows_same_origin_mutations(
    header_name: str,
    header_value: str,
) -> None:
    with _test_client() as client:
        response = client.post(
            "/state",
            headers={header_name: header_value},
        )

    assert response.status_code == 200


@pytest.mark.parametrize(
    ("base_url", "header_name", "header_value", "status_code"),
    [
        pytest.param(
            "http://vibesensor.local",
            "Origin",
            "http://vibesensor.local:8080",
            403,
            id="other-port-same-host",
        ),
        pytest.param(
            "http://10.4.0.1:8000",
            "Referer",
            "http://10.4.0.1/settings",
            403,
            id="default-port-page-against-dev-port",
        ),
        pytest.param(
            "http://10.4.0.1:8000",
            "Origin",
            "http://10.4.0.1:8000",
            200,
            id="same-host-and-port",
        ),
    ],
)
def test_local_mutation_safety_counts_the_port_as_part_of_the_origin(
    base_url: str, header_name: str, header_value: str, status_code: int
) -> None:
    """Another port on the same host is another origin: another app could send it."""
    with _test_client(base_url) as client:
        response = client.post("/state", headers={header_name: header_value})

    assert response.status_code == status_code


@pytest.mark.parametrize("header_value", ["not a url", "ftp://vibesensor.local"])
def test_local_mutation_safety_rejects_malformed_browser_origin(header_value: str) -> None:
    with _test_client() as client:
        response = client.post("/state", headers={"Origin": header_value})

    assert response.status_code == 403


def test_local_mutation_safety_allows_non_browser_local_clients() -> None:
    with _test_client() as client:
        response = client.post("/state")

    assert response.status_code == 200


def test_local_mutation_safety_allows_cross_origin_read_only_requests() -> None:
    with _test_client() as client:
        response = client.get("/state", headers={"Origin": "http://evil.local"})

    assert response.status_code == 200


def test_all_mutating_http_routes_are_classified_by_method(fake_state) -> None:
    router = create_router(fake_state)
    unsafe_routes = {
        (
            next(method for method in sorted(route.methods) if method in _UNSAFE_METHODS),
            route.path,
        )
        for route in iter_api_routes(router.routes)
        if isinstance(route, APIRoute)
        and route.methods is not None
        and route.methods.intersection(_UNSAFE_METHODS)
    }

    assert unsafe_routes == {
        ("DELETE", "/api/sensors/{sensor_id}"),
        ("DELETE", "/api/history/{run_id}"),
        ("DELETE", "/api/settings/cars/{car_id}"),
        ("POST", "/api/sensors/{sensor_id}/identify"),
        ("POST", "/api/sensors/{sensor_id}/location"),
        ("POST", "/api/esp-flash/cancel"),
        ("POST", "/api/esp-flash/start"),
        ("POST", "/api/recording/guided-phase"),
        ("POST", "/api/recording/start"),
        ("POST", "/api/recording/stop"),
        ("POST", "/api/settings/cars"),
        ("POST", "/api/settings/obd/pair"),
        ("POST", "/api/settings/obd/scan"),
        ("POST", "/api/system/browser-clock"),
        ("POST", "/api/update/cancel"),
        ("POST", "/api/update/start"),
        ("PUT", "/api/settings/analysis"),
        ("PUT", "/api/settings/cars/active"),
        ("PUT", "/api/settings/cars/{car_id}"),
        ("PUT", "/api/settings/language"),
        ("PUT", "/api/settings/speed-source"),
        ("PUT", "/api/settings/speed-unit"),
    }
