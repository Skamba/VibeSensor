from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from pytest_httpx import HTTPXMock
from test_support.httpx import (
    add_bytes_response,
    add_httpx_exception,
    add_json_response,
    add_text_response,
)

from vibesensor.updates.asset_download import DownloadStoppedError, download_release_asset
from vibesensor.updates.http_client import (
    read_json_response,
    read_text_response,
    stream_http_response,
)
from vibesensor.updates.releases.github_api import (
    GitHubApiClient,
    GitHubAsset,
    GitHubRelease,
)


def test_github_api_client_get_typed_json_sends_github_headers(httpx_mock: HTTPXMock) -> None:
    url = "https://api.github.com/repos/owner/repo/releases"
    add_json_response(httpx_mock, url=url, payload={"ok": True})
    client = GitHubApiClient()

    assert client.get_typed_json(url, response_type=dict[str, bool]) == {"ok": True}
    requests = httpx_mock.get_requests()
    assert len(requests) == 1
    assert requests[0].headers["Accept"] == "application/vnd.github+json"
    assert requests[0].headers["User-Agent"] == "VibeSensor-Updater"


def test_github_api_client_get_typed_json_maps_non_200_to_oserror(httpx_mock: HTTPXMock) -> None:
    url = "https://api.github.com/repos/owner/repo/releases"
    add_text_response(httpx_mock, url=url, text="busy", status_code=503)
    client = GitHubApiClient()

    with pytest.raises(OSError, match="HTTP 503"):
        client.get_typed_json(url, response_type=object)


def test_github_api_client_get_typed_json_includes_status_diagnostics(
    httpx_mock: HTTPXMock,
) -> None:
    url = "https://api.github.com/repos/owner/repo/releases"
    add_json_response(
        httpx_mock,
        url=url,
        payload={
            "message": "API rate limit exceeded",
            "documentation_url": "https://docs.github.com/rest",
        },
        status_code=403,
        headers={
            "x-github-request-id": "ABC:123",
            "x-ratelimit-limit": "60",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-used": "60",
            "x-ratelimit-reset": "1776841530",
        },
    )
    client = GitHubApiClient()

    with pytest.raises(OSError) as exc_info:
        client.get_typed_json(url, response_type=object)

    message = str(exc_info.value)
    assert "HTTP 403" in message
    assert "API rate limit exceeded" in message
    assert "x-github-request-id" in message
    assert "ABC:123" in message
    assert "x-ratelimit-remaining" in message
    assert "'0'" in message


def test_github_api_client_get_typed_json_rejects_invalid_json(httpx_mock: HTTPXMock) -> None:
    url = "https://api.github.com/repos/owner/repo/releases"
    add_text_response(httpx_mock, url=url, text="{not-json")
    client = GitHubApiClient()

    with pytest.raises(ValueError, match="invalid JSON"):
        client.get_typed_json(url, response_type=object)


def test_github_api_client_get_typed_json_decodes_release_records(httpx_mock: HTTPXMock) -> None:
    url = "https://api.github.com/repos/owner/repo/releases"
    add_json_response(
        httpx_mock,
        url=url,
        payload=[
            {
                "tag_name": "server-v2026.4.21.1",
                "draft": False,
                "prerelease": False,
                "assets": [{"name": "wheel.whl", "url": "https://a"}],
            }
        ],
    )
    client = GitHubApiClient()

    assert client.get_typed_json(url, response_type=list[GitHubRelease]) == [
        GitHubRelease(
            tag_name="server-v2026.4.21.1",
            draft=False,
            prerelease=False,
            assets=[GitHubAsset(name="wheel.whl", url="https://a")],
        )
    ]


def test_a_response_of_the_wrong_shape_is_an_error(httpx_mock: HTTPXMock) -> None:
    url = "https://api.github.com/repos/owner/repo/releases"
    add_json_response(
        httpx_mock,
        url=url,
        payload={"tag_name": "server-v2026.4.21.1", "draft": False, "prerelease": False},
    )

    with pytest.raises(ValueError, match="invalid JSON"):
        GitHubApiClient().get_typed_json(url, response_type=list[GitHubRelease])


def test_read_text_response_returns_an_error_status_instead_of_raising(
    httpx_mock: HTTPXMock,
) -> None:
    url = "http://127.0.0.1:8000/api/health"
    add_text_response(httpx_mock, url=url, text="booting", status_code=503)

    assert read_text_response(url, timeout_s=3.0, context="health") == (503, "booting")


def test_read_json_response_sends_the_method_headers_and_body(httpx_mock: HTTPXMock) -> None:
    url = "http://127.0.0.1:8000/api/settings/speed-source"
    add_text_response(httpx_mock, url=url, text='{"speed_source": "manual"}', method="PUT")

    answer: object = read_json_response(
        url,
        method="PUT",
        headers={"Content-Type": "application/json"},
        content=b'{"speed_source":"manual"}',
        timeout_s=3.0,
        context="simulator speed override",
    )

    assert answer == {"speed_source": "manual"}
    [request] = httpx_mock.get_requests()
    assert request.headers["Content-Type"] == "application/json"
    assert request.content == b'{"speed_source":"manual"}'


def test_stream_http_response_maps_timeout_to_oserror(httpx_mock: HTTPXMock) -> None:
    url = "https://api.github.com/repos/owner/repo/releases/assets/1"
    add_httpx_exception(
        httpx_mock,
        url=url,
        exception=httpx.ReadTimeout("timed out"),
    )
    with pytest.raises(OSError, match="timed out"):
        with stream_http_response(
            url,
            timeout_s=30,
            context="release asset",
            require_https=True,
        ):
            pytest.fail("stream should not succeed")


def test_download_release_asset_streams_response_to_disk(
    httpx_mock: HTTPXMock, tmp_path: Path
) -> None:
    url = "https://api.github.com/repos/owner/repo/releases/assets/1"
    add_bytes_response(httpx_mock, url=url, content=b"wheel-bytes")
    dest = tmp_path / "artifact.whl"

    download_release_asset(
        headers=GitHubApiClient().asset_headers(),
        url=url,
        dest=dest,
        timeout_s=30.0,
        max_bytes=1024,
        size_limit_message="too large",
    )

    assert dest.read_bytes() == b"wheel-bytes"


def test_download_release_asset_stops_when_asked_and_removes_the_partial_file(
    httpx_mock: HTTPXMock, tmp_path: Path
) -> None:
    url = "https://api.github.com/repos/owner/repo/releases/assets/1"
    add_bytes_response(httpx_mock, url=url, content=b"wheel-bytes")
    stop = threading.Event()
    stop.set()

    with pytest.raises(DownloadStoppedError):
        download_release_asset(
            headers=GitHubApiClient().asset_headers(),
            url=url,
            dest=tmp_path / "artifact.whl",
            timeout_s=30.0,
            max_bytes=1024,
            size_limit_message="too large",
            stop=stop,
        )

    assert list(tmp_path.iterdir()) == []


_ASSET_URL = "https://api.github.com/repos/owner/repo/releases/assets/1"


@pytest.mark.parametrize(
    ("respond", "max_bytes", "expected_error", "match"),
    [
        pytest.param(
            lambda mock: add_text_response(mock, url=_ASSET_URL, text="busy", status_code=503),
            1024,
            OSError,
            "HTTP 503",
            id="status-error",
        ),
        pytest.param(
            lambda mock: add_httpx_exception(
                mock, url=_ASSET_URL, exception=httpx.ConnectError("connection refused")
            ),
            1024,
            OSError,
            "connection refused",
            id="connection-failure",
        ),
        pytest.param(
            lambda mock: add_bytes_response(mock, url=_ASSET_URL, content=b"0123456789"),
            4,
            ValueError,
            "too large",
            id="oversized-payload",
        ),
    ],
)
def test_download_release_asset_maps_failures(
    httpx_mock: HTTPXMock,
    tmp_path: Path,
    respond: Callable[[HTTPXMock], None],
    max_bytes: int,
    expected_error: type[Exception],
    match: str,
) -> None:
    respond(httpx_mock)

    with pytest.raises(expected_error, match=match):
        download_release_asset(
            headers=GitHubApiClient().asset_headers(),
            url=_ASSET_URL,
            dest=tmp_path / "artifact.whl",
            timeout_s=30.0,
            max_bytes=max_bytes,
            size_limit_message="too large",
        )

    assert list(tmp_path.iterdir()) == []
