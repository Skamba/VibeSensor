from __future__ import annotations

import io
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from vibesensor.updates.firmware.firmware_bundle import safe_extractall
from vibesensor.updates.firmware.firmware_release_fetcher import GitHubReleaseFetcher
from vibesensor.updates.firmware.firmware_types import FirmwareCacheConfig
from vibesensor.updates.releases.github_api import (
    GitHubApiAssetRecord,
    GitHubApiClient,
    GitHubApiReleaseRecord,
)


def _make_fetcher(
    channel: str = "stable",
    *,
    client: GitHubApiClient | None = None,
) -> GitHubReleaseFetcher:
    config = FirmwareCacheConfig(firmware_repo="Skamba/VibeSensor", channel=channel)
    return GitHubReleaseFetcher(config, client=client)


def _make_zip(entries: dict[str, str | bytes]) -> io.BytesIO:
    """Create an in-memory zip with *entries* mapping name -> content."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    buf.seek(0)
    return buf


def _asset_record(name: str, url: str) -> GitHubApiAssetRecord:
    return GitHubApiAssetRecord(name=name, url=url)


def _release_record(
    *,
    tag_name: str,
    draft: bool,
    prerelease: bool,
    assets: list[GitHubApiAssetRecord],
) -> GitHubApiReleaseRecord:
    return GitHubApiReleaseRecord(
        tag_name=tag_name,
        draft=draft,
        prerelease=prerelease,
        assets=assets,
    )


# ---------------------------------------------------------------------------
# find_release – channel preference
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("channel", "expected_tag", "releases"),
    [
        pytest.param(
            "stable",
            "server-v2026.2.28",
            [
                _release_record(
                    tag_name="server-v2026.2.28",
                    draft=False,
                    prerelease=False,
                    assets=[
                        _asset_record(
                            "vibesensor-2026.2.28-py3-none-any.whl", "https://api.github.com/a"
                        ),
                        _asset_record("vibesensor-fw-v2026.2.28.zip", "https://api.github.com/b"),
                    ],
                ),
                _release_record(
                    tag_name="fw-v2026.2.27",
                    draft=False,
                    prerelease=False,
                    assets=[
                        _asset_record("vibesensor-fw-v2026.2.27.zip", "https://api.github.com/b")
                    ],
                ),
            ],
            id="stable-prefers-combined",
        ),
        pytest.param(
            "prerelease",
            "server-v2026.2.28-rc1",
            [
                _release_record(
                    tag_name="server-v2026.2.28-rc1",
                    draft=False,
                    prerelease=True,
                    assets=[
                        _asset_record(
                            "vibesensor-2026.2.28rc1-py3-none-any.whl",
                            "https://api.github.com/a",
                        ),
                        _asset_record(
                            "vibesensor-fw-v2026.2.28-rc1.zip", "https://api.github.com/b"
                        ),
                    ],
                ),
                _release_record(
                    tag_name="fw-v2026.2.28-rc1",
                    draft=False,
                    prerelease=True,
                    assets=[
                        _asset_record(
                            "vibesensor-fw-v2026.2.28-rc1.zip", "https://api.github.com/c"
                        )
                    ],
                ),
            ],
            id="prerelease-prefers-combined",
        ),
    ],
)
def test_find_release_prefers_combined_release_assets(
    channel: str,
    expected_tag: str,
    releases: list[GitHubApiReleaseRecord],
) -> None:
    client = MagicMock(spec=GitHubApiClient)
    client.get_typed_json.return_value = releases
    fetcher = _make_fetcher(channel, client=client)
    selected = fetcher.find_release()
    assert selected.tag_name == expected_tag


def test_find_release_raises_when_no_firmware_assets() -> None:
    releases = [
        _release_record(
            tag_name="server-v2026.2.27",
            draft=False,
            prerelease=False,
            assets=[
                _asset_record(
                    "vibesensor-2026.2.27-py3-none-any.whl",
                    "https://api.github.com/a",
                )
            ],
        ),
    ]

    client = MagicMock(spec=GitHubApiClient)
    client.get_typed_json.return_value = releases
    fetcher = _make_fetcher(client=client)

    with pytest.raises(ValueError, match="No eligible firmware release found"):
        fetcher.find_release()


# ---------------------------------------------------------------------------
# safe_extractall
# ---------------------------------------------------------------------------


def test_safe_extractall_rejects_path_traversal(tmp_path: Path) -> None:
    """Zip entries with ``../`` segments must be rejected."""
    buf = _make_zip({"../../etc/passwd": "pwned"})
    dest = tmp_path / "extract"
    dest.mkdir()
    with (
        zipfile.ZipFile(buf) as zf,
        pytest.raises(ValueError, match="outside the target directory"),
    ):
        safe_extractall(zf, dest)


def test_safe_extractall_allows_normal_entries(tmp_path: Path) -> None:
    """Normal zip entries must extract without error."""
    buf = _make_zip({"firmware/main.bin": b"\x00\x01\x02", "flash.json": '{"environments": []}'})
    dest = tmp_path / "extract"
    dest.mkdir()
    with zipfile.ZipFile(buf) as zf:
        safe_extractall(zf, dest)
    assert (dest / "firmware" / "main.bin").is_file()
    assert (dest / "flash.json").is_file()


def test_a_pinned_tag_fetches_exactly_that_release_whatever_the_channel() -> None:
    """Updates pin the firmware tag of the release they install, prerelease or not."""
    pinned = _release_record(
        tag_name="server-v2026.3.1-rc1",
        draft=False,
        prerelease=True,
        assets=[_asset_record("vibesensor-fw-v2026.3.1-rc1.zip", "https://api.github.com/fw")],
    )
    requested: list[str] = []

    class _GitHub(GitHubApiClient):
        def get_typed_json(self, url: str, *, response_type: object) -> object:
            requested.append(url)
            return pinned

    config = FirmwareCacheConfig(
        firmware_repo="Skamba/VibeSensor", channel="stable", pinned_tag="server-v2026.3.1-rc1"
    )
    fetcher = GitHubReleaseFetcher(config, client=_GitHub(token="", context="firmware"))

    release = fetcher.find_release()

    assert requested == [
        "https://api.github.com/repos/Skamba/VibeSensor/releases/tags/server-v2026.3.1-rc1"
    ]
    assert fetcher.find_firmware_asset(release).name == "vibesensor-fw-v2026.3.1-rc1.zip"


def test_a_draft_release_is_never_selected_and_none_eligible_is_an_error() -> None:
    from vibesensor.updates.firmware.firmware_release_selection import (
        find_firmware_asset,
        select_firmware_release,
    )

    fw = [_asset_record("vibesensor-fw-v1.zip", "https://api.github.com/fw")]
    wheel_only = [_asset_record("vibesensor-1-py3-none-any.whl", "https://api.github.com/w")]
    draft = _release_record(tag_name="server-v3", draft=True, prerelease=False, assets=fw)
    no_bundle = _release_record(
        tag_name="server-v2", draft=False, prerelease=False, assets=wheel_only
    )
    stable = _release_record(tag_name="server-v1", draft=False, prerelease=False, assets=fw)

    assert (
        select_firmware_release([draft, no_bundle, stable], channel="stable", firmware_repo="o/r")
        is stable
    )
    with pytest.raises(ValueError, match="No eligible firmware release found for channel 'stable'"):
        select_firmware_release([draft, no_bundle], channel="stable", firmware_repo="o/r")
    with pytest.raises(ValueError, match="No firmware bundle asset found in release 'server-v2'"):
        find_firmware_asset(no_bundle)


def test_a_firmware_asset_is_downloaded_as_the_binary_with_the_token_and_a_size_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without ``Accept: application/octet-stream`` GitHub's asset URL answers JSON."""
    from vibesensor.updates.firmware import firmware_release_fetcher
    from vibesensor.updates.releases.github_api import GitHubApiAssetRecord

    requests: list[dict[str, object]] = []

    def fake_download(**kwargs: object) -> None:
        requests.append(kwargs)
        Path(str(kwargs["dest"])).write_bytes(b"PK")

    monkeypatch.setattr(firmware_release_fetcher, "download_release_asset", fake_download)
    fetcher = GitHubReleaseFetcher(
        FirmwareCacheConfig(cache_dir=str(tmp_path), github_token="ghp_test")
    )
    dest = tmp_path / "downloads" / "bundle.zip"

    path = fetcher.download_asset(
        GitHubApiAssetRecord(name="vibesensor-fw.zip", url="https://api.github.com/assets/9"),
        dest,
    )

    assert path == dest and dest.read_bytes() == b"PK"
    [request] = requests
    headers = request["headers"]
    assert isinstance(headers, dict)
    assert headers["Accept"] == "application/octet-stream"
    assert headers["Authorization"].endswith("ghp_test")
    assert request["url"] == "https://api.github.com/assets/9"
    assert isinstance(request["max_bytes"], int) and request["max_bytes"] > 0
