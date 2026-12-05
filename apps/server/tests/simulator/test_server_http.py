"""Simulator HTTP helper coverage for health checks and speed overrides."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable

import httpx
import pytest
from pytest_httpx import HTTPXMock
from test_support.httpx import add_httpx_exception, add_json_response, add_text_response

from vibesensor.simulator.server_http import (
    check_server_running,
    local_server_command,
    set_server_speed_override_kmh,
)

_SENSORS_URL = "http://127.0.0.1:8000/api/sensors"
_SPEED_SOURCE_URL = "http://127.0.0.1:8000/api/settings/speed-source"


@pytest.mark.parametrize(
    ("mock_response", "expected"),
    [
        pytest.param(
            lambda m: add_text_response(
                m, url=_SENSORS_URL, text="{}", headers={"Content-Type": "application/json"}
            ),
            True,
            id="200",
        ),
        pytest.param(
            lambda m: add_text_response(m, url=_SENSORS_URL, text="booting", status_code=503),
            False,
            id="non-200",
        ),
        pytest.param(
            lambda m: add_httpx_exception(
                m, url=_SENSORS_URL, exception=httpx.ReadTimeout("timed out")
            ),
            False,
            id="timeout",
        ),
        pytest.param(
            lambda m: add_httpx_exception(
                m, url=_SENSORS_URL, exception=httpx.ConnectError("connection refused")
            ),
            False,
            id="connection-failure",
        ),
    ],
)
def test_check_server_running(
    httpx_mock: HTTPXMock, mock_response: Callable[[HTTPXMock], None], expected: bool
) -> None:
    mock_response(httpx_mock)

    assert check_server_running("127.0.0.1", 8000, timeout_s=0.5) is expected


def test_set_server_speed_override_uses_http_api_snake_case(httpx_mock: HTTPXMock) -> None:
    url = "http://127.0.0.1:8000/api/settings/speed-source"
    add_json_response(
        httpx_mock,
        url=url,
        method="PUT",
        payload={
            "speed_source": "manual",
            "manual_speed_kph": 55.0,
            "stale_timeout_s": 10.0,
        },
    )

    applied = set_server_speed_override_kmh("127.0.0.1", 8000, 55.0, 1.5)

    requests = httpx_mock.get_requests()
    assert len(requests) == 1
    assert {
        "url": str(requests[0].url),
        "method": requests[0].method,
        "content_type": requests[0].headers["Content-Type"],
        "body": json.loads(requests[0].content.decode("utf-8")),
    } == {
        "url": url,
        "method": "PUT",
        "content_type": "application/json",
        "body": {"speed_source": "manual", "manual_speed_kph": 55.0},
    }
    assert applied == 55.0


def test_set_server_speed_override_returns_none_for_malformed_response_payload(
    httpx_mock: HTTPXMock,
) -> None:
    url = "http://127.0.0.1:8000/api/settings/speed-source"
    add_json_response(
        httpx_mock,
        url=url,
        method="PUT",
        payload={"speed_source": "manual", "manual_speed_kph": "55.0"},
    )

    assert set_server_speed_override_kmh("127.0.0.1", 8000, 55.0, 1.5) is None


@pytest.mark.parametrize(
    ("mock_failure", "message"),
    [
        pytest.param(
            lambda m: add_text_response(
                m, url=_SPEED_SOURCE_URL, text="busy", status_code=503, method="PUT"
            ),
            "HTTP 503",
            id="status",
        ),
        pytest.param(
            lambda m: add_httpx_exception(
                m,
                url=_SPEED_SOURCE_URL,
                method="PUT",
                exception=httpx.ConnectError("connection refused"),
            ),
            "connection refused",
            id="connection",
        ),
    ],
)
def test_set_server_speed_override_propagates_failures(
    httpx_mock: HTTPXMock, mock_failure: Callable[[HTTPXMock], None], message: str
) -> None:
    mock_failure(httpx_mock)

    with pytest.raises(OSError, match=message):
        set_server_speed_override_kmh("127.0.0.1", 8000, 55.0, 1.5)


def test_the_auto_started_server_command_runs_the_server_cli(tmp_path) -> None:
    """The simulator's auto-start runs the ``vibesensor-server`` entry point; a
    package without ``__main__`` (``-m vibesensor.app``) exited 1 at once."""
    command = local_server_command(tmp_path / "config.yaml")

    completed = subprocess.run(
        [*command[: command.index("--config")], "--help"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert command[command.index("--config") :] == ["--config", str(tmp_path / "config.yaml")]
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.startswith("usage: ")
    assert "Run VibeSensor server" in completed.stdout
