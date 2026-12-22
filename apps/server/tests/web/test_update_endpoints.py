"""HTTP client tests for update and ESP flash endpoints."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vibesensor.common.exceptions import UpdateError
from vibesensor.updates.firmware.esp_flash_types import (
    EspFlashState,
    EspFlashStatus,
    SerialPortInfo,
)
from vibesensor.updates.models import (
    UpdateIssue,
    UpdateJobStatus,
    UpdatePhase,
    UpdateRequest,
    UpdateRuntimeDetails,
    UpdateState,
    UpdateTransport,
    UsbInternetStatus,
)
from vibesensor.web.updates import create_update_routes


def _make_update_status(
    *,
    state: UpdateState = UpdateState.idle,
    phase: UpdatePhase = UpdatePhase.idle,
    transport: UpdateTransport = UpdateTransport.wifi,
    ssid: str | None = None,
    uplink_interface: str | None = None,
) -> UpdateJobStatus:
    return UpdateJobStatus(
        state=state,
        phase=phase,
        transport=transport,
        started_at=10.0 if state != UpdateState.idle else None,
        phase_started_at=12.0 if state == UpdateState.running else None,
        updated_at=15.0,
        ssid=ssid,
        uplink_interface=uplink_interface,
        issues=[UpdateIssue(phase="restore", message="warning", detail="detail")],
        log_tail=["line-1", "line-2"],
        runtime=UpdateRuntimeDetails(
            version="1.2.3",
            commit="deadbeef",
            ui_source_hash="ui-hash",
            static_assets_hash="assets-hash",
            static_build_source_hash="build-hash",
            static_build_commit="build-commit",
            assets_verified=True,
            has_packaged_static=True,
        ),
    )


@pytest.fixture
def update_client(fake_state):
    app = FastAPI()
    app.include_router(
        create_update_routes(fake_state.update_manager, fake_state.esp_flash_manager)
    )
    with TestClient(app) as client:
        yield client, fake_state


def test_get_update_status_returns_serialized_status(update_client) -> None:
    client, state = update_client
    state.update_manager.status = _make_update_status(
        state=UpdateState.running,
        phase=UpdatePhase.checking,
        ssid="GarageNet",
    )

    response = client.get("/api/update/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["state"] == "running"
    assert payload["phase"] == "checking"
    assert payload["transport"] == "wifi"
    assert payload["ssid"] == "GarageNet"
    assert payload["runtime"]["assets_verified"] is True
    assert payload["issues"][0]["phase"] == "restore"


def test_get_update_internet_status_returns_serialized_snapshot(update_client) -> None:
    client, state = update_client
    state.update_manager.get_usb_internet_status.return_value = UsbInternetStatus(
        detected=True,
        usable=True,
        interface_name="usb0",
        connection_name="iPhone USB",
        driver="ipheth",
        ipv4_addresses=("172.20.10.2/28",),
        gateway="172.20.10.1",
        has_default_route=True,
        diagnostic="USB internet is ready on 'usb0'.",
    )

    response = client.get("/api/update/internet-status")

    assert response.status_code == 200
    assert response.json() == {
        "detected": True,
        "usable": True,
        "interface_name": "usb0",
        "connection_name": "iPhone USB",
        "driver": "ipheth",
        "ipv4_addresses": ["172.20.10.2/28"],
        "gateway": "172.20.10.1",
        "has_default_route": True,
        "diagnostic": "USB internet is ready on 'usb0'.",
    }


@pytest.mark.parametrize(
    ("body", "expected", "request_to_manager"),
    [
        pytest.param(
            {"transport": "wifi", "ssid": "GarageNet", "password": "secret123"},
            {"status": "started", "transport": "wifi", "ssid": "GarageNet"},
            UpdateRequest("GarageNet", "secret123"),
            id="wifi",
        ),
        pytest.param(
            {"ssid": "  OpenNet "},
            {"status": "started", "transport": "wifi", "ssid": "  OpenNet "},
            UpdateRequest("OpenNet"),
            id="open-wifi-with-spaces-around-the-name",
        ),
        pytest.param(
            {"ssid": "x" * 64, "password": "p" * 128},
            {"status": "started", "transport": "wifi", "ssid": "x" * 64},
            UpdateRequest("x" * 64, "p" * 128),
            id="longest",
        ),
        pytest.param(
            {"transport": "usb_internet"},
            {"status": "started", "transport": "usb_internet", "ssid": None},
            UpdateRequest(transport=UpdateTransport.usb_internet),
            id="usb-internet",
        ),
    ],
)
def test_start_update_returns_started_response(
    update_client,
    body: dict[str, str],
    expected: dict[str, object],
    request_to_manager: UpdateRequest,
) -> None:
    client, state = update_client

    response = client.post("/api/update/start", json=body)

    assert response.status_code == 200
    assert response.json() == expected
    state.update_manager.start.assert_called_once_with(request_to_manager)


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, "ssid"),
        ({"ssid": ""}, "ssid"),
        ({"ssid": "   "}, "ssid"),
        ({"ssid": "x" * 65}, "ssid"),
        ({"ssid": "Net", "password": "p" * 129}, "password"),
        ({"transport": "usb_internet", "ssid": "Net"}, "ssid"),
        ({"transport": "usb_internet", "password": "secret"}, "password"),
    ],
)
def test_start_update_rejects_an_invalid_request(
    update_client, body: dict[str, str], field: str
) -> None:
    client, state = update_client

    response = client.post("/api/update/start", json=body)

    assert response.status_code == 422
    assert field in response.text
    state.update_manager.start.assert_not_called()


@pytest.mark.parametrize(
    ("manager_name", "path"),
    [
        pytest.param("update_manager", "/api/update/cancel", id="update"),
        pytest.param("esp_flash_manager", "/api/esp-flash/cancel", id="esp-flash"),
    ],
)
def test_cancel_returns_cancelled_flag(update_client, manager_name: str, path: str) -> None:
    client, state = update_client
    manager = getattr(state, manager_name)
    manager.cancel.return_value = True

    response = client.post(path)

    assert response.status_code == 200
    assert response.json() == {"cancelled": True}
    manager.cancel.assert_called_once_with()


def test_list_esp_flash_ports_returns_detected_ports(update_client) -> None:
    client, state = update_client
    state.esp_flash_manager.list_ports.return_value = [
        SerialPortInfo(
            port="/dev/ttyUSB0",
            description="USB Serial",
            vid=0x10C4,
            pid=0xEA60,
            serial_number="abc123",
        )
    ]

    response = client.get("/api/esp-flash/ports")

    assert response.status_code == 200
    assert response.json()["ports"] == [
        {
            "port": "/dev/ttyUSB0",
            "description": "USB Serial",
            "vid": 4292,
            "pid": 60000,
            "serial_number": "abc123",
        }
    ]


def test_start_esp_flash_returns_started_response(update_client) -> None:
    client, state = update_client
    state.esp_flash_manager.start.return_value = 7

    response = client.post(
        "/api/esp-flash/start",
        json={"port": "/dev/ttyUSB0", "auto_detect": False},
    )

    assert response.status_code == 200
    assert response.json() == {"status": "started", "job_id": 7}
    state.esp_flash_manager.start.assert_called_once_with(
        port="/dev/ttyUSB0",
        auto_detect=False,
    )


@pytest.mark.parametrize("body", [{"auto_detect": False}, {"auto_detect": False, "port": ""}])
def test_start_esp_flash_rejects_missing_port_when_auto_detect_disabled(
    update_client, body: dict[str, object]
) -> None:
    client, _state = update_client

    response = client.post("/api/esp-flash/start", json=body)

    assert response.status_code == 422
    assert "port is required when auto_detect is False" in str(response.json())


def test_get_esp_flash_status_returns_serialized_status(update_client) -> None:
    client, state = update_client
    state.esp_flash_manager.status = EspFlashStatus(
        state=EspFlashState.running,
        phase="flashing",
        job_id=3,
        selected_port="/dev/ttyUSB0",
        auto_detect=False,
        started_at=10.0,
        last_success_at=5.0,
        log_count=12,
    )

    response = client.get("/api/esp-flash/status")

    assert response.status_code == 200
    assert response.json() == {
        "state": "running",
        "phase": "flashing",
        "job_id": 3,
        "selected_port": "/dev/ttyUSB0",
        "auto_detect": False,
        "started_at": 10.0,
        "finished_at": None,
        "last_success_at": 5.0,
        "exit_code": None,
        "error": None,
        "log_count": 12,
    }


def test_get_esp_flash_logs_uses_after_query_param(update_client) -> None:
    client, state = update_client
    state.esp_flash_manager.logs_since.return_value = {
        "from_index": 4,
        "next_index": 6,
        "lines": ["line 5", "line 6"],
    }

    response = client.get("/api/esp-flash/logs", params={"after": 4})

    assert response.status_code == 200
    assert response.json() == {
        "from_index": 4,
        "next_index": 6,
        "lines": ["line 5", "line 6"],
    }
    state.esp_flash_manager.logs_since.assert_called_once_with(4)


def test_get_esp_flash_history_returns_attempts(update_client) -> None:
    client, state = update_client
    state.esp_flash_manager.history.return_value = [
        EspFlashStatus(
            job_id=5,
            state=EspFlashState.success,
            selected_port="/dev/ttyUSB0",
            auto_detect=False,
            started_at=10.0,
            finished_at=20.0,
            exit_code=0,
            error=None,
        )
    ]

    response = client.get("/api/esp-flash/history")

    assert response.status_code == 200
    assert response.json() == {
        "attempts": [
            {
                "job_id": 5,
                "state": "success",
                "selected_port": "/dev/ttyUSB0",
                "auto_detect": False,
                "started_at": 10.0,
                "finished_at": 20.0,
                "exit_code": 0,
                "error": None,
            }
        ]
    }


_UPDATE_START = ("update_manager", "/api/update/start", {"transport": "wifi", "ssid": "x"})
_FLASH_START = ("esp_flash_manager", "/api/esp-flash/start", {"port": None, "auto_detect": True})


@pytest.mark.parametrize(
    ("endpoint", "error", "status_code"),
    [
        pytest.param(
            _UPDATE_START,
            UpdateError("Update already in progress", status="conflict"),
            409,
            id="update-conflict-409",
        ),
        pytest.param(
            _FLASH_START,
            UpdateError("Flash already in progress", status="conflict"),
            409,
            id="esp-flash-conflict-409",
        ),
    ],
)
def test_start_endpoints_map_errors_to_http_status(
    update_client,
    endpoint: tuple[str, str, dict[str, object]],
    error: Exception,
    status_code: int,
) -> None:
    client, state = update_client
    manager_name, path, body = endpoint
    getattr(state, manager_name).start.side_effect = error

    response = client.post(path, json=body)

    assert response.status_code == status_code
    assert response.json()["detail"] == str(error)
