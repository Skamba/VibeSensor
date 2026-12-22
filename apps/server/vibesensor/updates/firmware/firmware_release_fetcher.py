"""Find the GitHub release whose firmware bundle to use, and download it."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from vibesensor.updates.asset_download import download_release_asset
from vibesensor.updates.releases.github_api import GitHubApiClient, GitHubAsset, GitHubRelease

LOGGER = logging.getLogger(__name__)

__all__ = ["FirmwareReleaseFetcher"]

_MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class FirmwareReleaseFetcher:
    """Fetch firmware bundles from *repo*: *pinned_tag*'s, or else *channel*'s latest."""

    repo: str
    channel: str
    client: GitHubApiClient
    pinned_tag: str = ""

    def find_release(self) -> GitHubRelease:
        """The pinned release, or the newest with a bundle, preferring the channel's kind."""
        if self.pinned_tag:
            LOGGER.info("Fetching pinned release: %s", self.pinned_tag)
            return self.client.release_by_tag(self.repo, self.pinned_tag)

        LOGGER.info("Fetching releases for channel '%s'", self.channel)
        candidates = [
            release
            for release in self.client.list_releases(self.repo)
            if not release.draft and _bundle_asset(release) is not None
        ]
        wants_prerelease = self.channel in ("prerelease", "edge")
        for release in candidates:
            if release.prerelease is wants_prerelease:
                return release
        if candidates:
            return candidates[0]
        raise ValueError(
            f"No eligible firmware release found for channel '{self.channel}' in {self.repo}",
        )

    def find_firmware_asset(self, release: GitHubRelease) -> GitHubAsset:
        asset = _bundle_asset(release)
        if asset is None:
            raise ValueError(
                f"No firmware bundle asset found in release '{release.tag_name}'. "
                "Expected an asset named vibesensor-fw-*.zip",
            )
        return asset

    def download_asset(self, asset: GitHubAsset, dest: Path) -> None:
        """Download a firmware bundle zip to *dest*."""
        LOGGER.info("Downloading firmware asset: %s", asset.name)
        download_release_asset(
            headers=self.client.asset_headers(),
            url=asset.url,
            dest=dest,
            timeout_s=120,
            max_bytes=_MAX_DOWNLOAD_BYTES,
            size_limit_message=(
                f"Firmware asset exceeds {_MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB "
                "size limit; aborting download to prevent OOM."
            ),
        )


def _bundle_asset(release: GitHubRelease) -> GitHubAsset | None:
    return next(
        (
            asset
            for asset in release.assets
            if asset.name.startswith("vibesensor-fw-") and asset.name.endswith(".zip")
        ),
        None,
    )
