"""Find the latest server release on GitHub and download its wheel and wheelhouse."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from packaging.version import InvalidVersion, Version

from vibesensor.updates.asset_download import download_release_asset
from vibesensor.updates.releases.github_api import GitHubApiClient, GitHubAsset

LOGGER = logging.getLogger(__name__)

__all__ = ["ReleaseInfo", "ServerReleaseFetcher", "select_update_release"]

_TAG_PREFIX = "server-v"
_MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ReleaseInfo:
    """A server release: its wheel and, when it has one, its Pi dependency wheelhouse."""

    tag: str
    version: str
    asset_name: str
    asset_url: str
    sha256: str = ""
    wheelhouse_name: str = ""
    wheelhouse_url: str = ""
    wheelhouse_sha256: str = ""


class ServerReleaseFetcher:
    """Fetch server releases (wheel + Pi dependency wheelhouse) from GitHub Releases."""

    __slots__ = ("_client", "_repo")

    def __init__(self, repo: str, client: GitHubApiClient) -> None:
        self._repo = repo
        self._client = client

    def find_latest_release(self) -> ReleaseInfo:
        """The newest published ``server-v*`` release; ``ValueError`` when there is none."""
        LOGGER.info("Querying releases from %s", self._repo)
        for release in self._client.list_releases(self._repo):
            version = release.tag_name.removeprefix(_TAG_PREFIX)
            if release.draft or version == release.tag_name or not _is_version(version):
                continue
            wheel = _find_asset(release.assets, "vibesensor", ".whl")
            if wheel is None:
                continue
            wheel_sha256 = _trusted_sha256(wheel)
            if not wheel_sha256:
                raise ValueError(
                    f"Server release {release.tag_name} is missing a trusted SHA-256 digest "
                    f"for {wheel.name}",
                )
            wheelhouse = _find_asset(release.assets, "vibesensor-wheelhouse-", ".tar")
            return ReleaseInfo(
                tag=release.tag_name,
                version=version,
                asset_name=wheel.name,
                asset_url=wheel.url,
                sha256=wheel_sha256,
                wheelhouse_name=wheelhouse.name if wheelhouse else "",
                wheelhouse_url=wheelhouse.url if wheelhouse else "",
                wheelhouse_sha256=_trusted_sha256(wheelhouse) if wheelhouse else "",
            )
        raise ValueError(f"No server release found with tag 'server-v*' in {self._repo}")

    def download_asset(
        self, name: str, url: str, dest_dir: Path, *, stop: threading.Event | None = None
    ) -> Path:
        """Download one release asset (the wheel or the wheelhouse) into *dest_dir*.

        Setting *stop* ends a running download (see ``download_release_asset``).
        """
        dest = dest_dir / name
        LOGGER.info("Downloading %s", name)
        download_release_asset(
            headers=self._client.asset_headers(),
            url=url,
            dest=dest,
            timeout_s=300,
            max_bytes=_MAX_DOWNLOAD_BYTES,
            size_limit_message=f"Asset exceeds {_MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB limit",
            stop=stop,
        )
        LOGGER.info("Downloaded %s", name)
        return dest


def _is_version(text: str) -> bool:
    """The version names the venv slot directory and is compared with the
    installed one: a tag without a real version is no release."""
    try:
        Version(text)
    except InvalidVersion:
        return False
    return True


def _find_asset(assets: Iterable[GitHubAsset], prefix: str, suffix: str) -> GitHubAsset | None:
    return next(
        (a for a in assets if a.name.startswith(prefix) and a.name.endswith(suffix)),
        None,
    )


def _trusted_sha256(asset: GitHubAsset) -> str:
    """The SHA-256 GitHub computed for *asset*; "" when it gives none."""
    match = re.fullmatch(r"sha256:\s*([0-9a-f]{64})\s*", asset.digest or "", re.IGNORECASE)
    return match[1].lower() if match else ""


def select_update_release(
    *, current_version: str, latest_release: ReleaseInfo
) -> ReleaseInfo | None:
    """Return *latest_release* only when it is newer than *current_version*."""
    if latest_release.version == current_version:
        return None
    try:
        if Version(latest_release.version) > Version(current_version):
            return latest_release
    except InvalidVersion:
        LOGGER.warning(
            "Could not compare versions %r vs %r; treating as update",
            latest_release.version,
            current_version,
            exc_info=True,
        )
        return latest_release
    LOGGER.info(
        "Latest release %s is not newer than current %s; skipping",
        latest_release.version,
        current_version,
    )
    return None
