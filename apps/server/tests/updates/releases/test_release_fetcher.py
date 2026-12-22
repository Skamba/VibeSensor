"""Tests for updater server release helpers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from vibesensor.updates.releases import release_fetcher
from vibesensor.updates.releases.github_api import (
    GitHubApiClient,
    GitHubAsset,
    GitHubRelease,
)
from vibesensor.updates.releases.release_fetcher import (
    ReleaseInfo,
    ServerReleaseFetcher,
    select_update_release,
)


def _asset_record(
    *,
    name: str,
    url: str,
    digest: str = "",
) -> GitHubAsset:
    return GitHubAsset(name=name, url=url, digest=digest)


def _release_record(
    *,
    tag_name: str,
    draft: bool,
    prerelease: bool,
    assets: list[GitHubAsset],
) -> GitHubRelease:
    return GitHubRelease(
        tag_name=tag_name,
        draft=draft,
        prerelease=prerelease,
        assets=assets,
    )


class TestValidateUrl:
    @pytest.mark.parametrize(
        "url",
        [
            "http://example.com/release.whl",
            "ftp://example.com/release.whl",
        ],
        ids=["http", "ftp"],
    )
    def test_non_https_rejected(self, url: str) -> None:
        with pytest.raises(ValueError, match="non-HTTPS"):
            GitHubApiClient().get_typed_json(url, response_type=object)


class TestGitHubApiClient:
    def test_api_headers_without_token(self) -> None:
        headers = GitHubApiClient().api_headers()

        assert "Authorization" not in headers
        assert headers["Accept"] == "application/vnd.github+json"

    def test_api_headers_with_token(self) -> None:
        headers = GitHubApiClient(token="ghp_test").api_headers()

        assert headers["Authorization"] == "Bearer ghp_test"


MOCK_RELEASES = [
    _release_record(
        tag_name="fw-v2025.6.14",
        draft=False,
        prerelease=False,
        assets=[
            _asset_record(
                name="vibesensor-fw-v2025.6.14.zip", url="https://api.github.com/fw-asset"
            )
        ],
    ),
    _release_record(
        tag_name="server-v2025.6.15",
        draft=False,
        prerelease=False,
        assets=[
            _asset_record(
                name="vibesensor-2025.6.15-py3-none-any.whl",
                url="https://api.github.com/assets/456",
                digest=f"sha256:{'a' * 64}",
            ),
            _asset_record(
                name="vibesensor-wheelhouse-2025.6.15-cp313-linux_armv7l.tar",
                url="https://api.github.com/assets/457",
                digest=f"sha256:{'c' * 64}",
            ),
        ],
    ),
    _release_record(
        tag_name="server-v2025.6.14",
        draft=False,
        prerelease=False,
        assets=[
            _asset_record(
                name="vibesensor-2025.6.14-py3-none-any.whl",
                url="https://api.github.com/assets/123",
                digest=f"sha256:{'b' * 64}",
            )
        ],
    ),
]


class TestServerReleaseFetcher:
    @staticmethod
    def _find_latest(releases: list[GitHubRelease]) -> ReleaseInfo:
        client = MagicMock(spec=GitHubApiClient)
        client.list_releases.return_value = releases
        return ServerReleaseFetcher("Skamba/VibeSensor", client).find_latest_release()

    def test_find_latest_release(self) -> None:
        release = self._find_latest(MOCK_RELEASES)

        assert release.tag == "server-v2025.6.15"
        assert release.version == "2025.6.15"
        assert release.asset_name == "vibesensor-2025.6.15-py3-none-any.whl"
        assert release.sha256 == "a" * 64
        assert release.wheelhouse_name == "vibesensor-wheelhouse-2025.6.15-cp313-linux_armv7l.tar"
        assert release.wheelhouse_url == "https://api.github.com/assets/457"
        assert release.wheelhouse_sha256 == "c" * 64

    def test_find_latest_skips_draft(self) -> None:
        releases = [
            _release_record(
                tag_name="server-v2025.6.16",
                draft=True,
                prerelease=False,
                assets=[
                    _asset_record(name="vibesensor-2025.6.16-py3-none-any.whl", url="https://a")
                ],
            ),
            *MOCK_RELEASES,
        ]

        assert self._find_latest(releases).tag == "server-v2025.6.15"

    @pytest.mark.parametrize("tag", ["server-v", "server-vnext", "server-v1.0/../2.0"])
    def test_find_latest_skips_a_tag_that_names_no_version(self, tag: str) -> None:
        """The version names the venv slot directory: an empty or path-like one
        would build, and on failure delete, a directory holding the live slot."""
        releases = [
            _release_record(
                tag_name=tag,
                draft=False,
                prerelease=False,
                assets=[
                    _asset_record(
                        name="vibesensor-9.9.9-py3-none-any.whl",
                        url="https://a",
                        digest="sha256:" + "d" * 64,
                    )
                ],
            ),
            *MOCK_RELEASES,
        ]

        assert self._find_latest(releases).tag == "server-v2025.6.15"

    @pytest.mark.parametrize(
        "releases",
        [
            pytest.param(
                [
                    _release_record(
                        tag_name="fw-v2025.6.15",
                        draft=False,
                        prerelease=False,
                        assets=[
                            _asset_record(name="vibesensor-fw-v2025.6.15.zip", url="https://a")
                        ],
                    ),
                ],
                id="firmware-only-tags",
            ),
            pytest.param([], id="empty-releases"),
        ],
    )
    def test_find_latest_no_server_release(self, releases: list[GitHubRelease]) -> None:
        with pytest.raises(ValueError, match="No server release found"):
            self._find_latest(releases)

    @pytest.mark.parametrize(
        "digest",
        [
            pytest.param("", id="none"),
            pytest.param(f"sha256:{'g' * 64}", id="non-hex"),
            pytest.param(f"sha256:{'a' * 63}", id="short"),
            pytest.param(f"md5:{'a' * 64}", id="other-algorithm"),
        ],
    )
    def test_find_latest_rejects_release_without_trusted_digest(self, digest: str) -> None:
        wheel = _asset_record(
            name="vibesensor-2025.6.15-py3-none-any.whl", url="https://a", digest=digest
        )
        release = _release_record(
            tag_name="server-v2025.6.15", draft=False, prerelease=False, assets=[wheel]
        )

        with pytest.raises(ValueError, match="missing a trusted SHA-256 digest"):
            self._find_latest([release])

    def test_download_asset(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_download(*, url: str, dest: Path, headers: dict[str, str], **_: object) -> None:
            assert url == "https://api.github.com/assets/456"
            assert headers["Accept"] == "application/octet-stream"
            dest.write_bytes(b"fake-wheel-content")

        monkeypatch.setattr(release_fetcher, "download_release_asset", fake_download)

        path = ServerReleaseFetcher("Skamba/VibeSensor", GitHubApiClient()).download_asset(
            "vibesensor-2025.6.15-py3-none-any.whl",
            "https://api.github.com/assets/456",
            dest_dir=tmp_path,
        )

        assert path == tmp_path / "vibesensor-2025.6.15-py3-none-any.whl"
        assert path.read_bytes() == b"fake-wheel-content"


@pytest.mark.parametrize(
    ("current", "latest", "installs"),
    [
        ("2025.6.14", "2025.6.15", True),
        ("2025.6.15", "2025.6.15", False),
        ("2025.6.16", "2025.6.15", False),
        # Versions that cannot be compared: the release is offered.
        ("1.0.0", "!!!INVALID!!!", True),
    ],
)
def test_only_a_newer_release_is_installed(current: str, latest: str, installs: bool) -> None:
    release = ReleaseInfo(
        tag=f"server-v{latest}", version=latest, asset_name="v.whl", asset_url="https://a"
    )

    selected = select_update_release(current_version=current, latest_release=release)

    assert selected is (release if installs else None)
