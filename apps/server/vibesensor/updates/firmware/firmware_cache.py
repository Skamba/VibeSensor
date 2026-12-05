"""ESP firmware cache management: download, validate, and activate bundles from GitHub Releases.

The Pi runtime never builds firmware from source. Instead, it fetches prebuilt
firmware bundles from GitHub Releases and caches them locally. Flashing uses
only locally cached firmware (downloaded or baseline).

Cache directory structure::

    <cache_root>/
        current/            # atomically activated downloaded bundle
            flash.json
            m5stack_atom/...
            _meta.json      # {tag, asset, timestamp, sha256, source: "downloaded"}
        baseline/           # embedded in Pi image at build time
            flash.json
            m5stack_atom/...
            _meta.json      # {tag, asset, timestamp, sha256, source: "baseline"}
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from pathlib import Path

from vibesensor.updates.firmware.firmware_bundle import (
    MANIFEST_FILE,
    dir_sha256,
    extract_bundle_archive,
    read_manifest,
    read_meta,
    select_environment,
    validate_bundle,
    write_meta,
)
from vibesensor.updates.firmware.firmware_release_fetcher import GitHubReleaseFetcher
from vibesensor.updates.firmware.firmware_types import BundleMeta, FirmwareCacheConfig

LOGGER = logging.getLogger(__name__)

__all__ = ["FirmwareCache", "refresh_cache_cli"]

type _ManifestStamp = tuple[int, int, int] | None


def _manifest_stamp(bundle_dir: Path) -> _ManifestStamp:
    try:
        stat = (bundle_dir / MANIFEST_FILE).stat()
    except OSError:
        return None
    return (stat.st_ino, stat.st_mtime_ns, stat.st_size)


def _fsync_path(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_tree(root: Path) -> None:
    """Flush every file and directory under *root* (and *root*) to disk."""
    for path in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        _fsync_path(path)
    _fsync_path(root)


class FirmwareCache:
    """Manage local firmware cache with downloaded and baseline bundles."""

    def __init__(self, config: FirmwareCacheConfig | None = None) -> None:
        self._config = config or FirmwareCacheConfig()
        self._cache_dir = Path(self._config.cache_dir)
        self._bundled_version_key: tuple[str, _ManifestStamp, _ManifestStamp] | None = None
        self._bundled_version = ""

    @property
    def current_dir(self) -> Path:
        return self._cache_dir / "current"

    @property
    def baseline_dir(self) -> Path:
        return self._cache_dir / "baseline"

    def active_bundle_dir(self) -> Path | None:
        """Return the active firmware bundle directory, or None.

        Selection rules:
        1. If a validated downloaded cache exists, use it.
        2. Else if an embedded baseline exists and validates, use it.
        3. Else None.
        """
        if self.current_dir.is_dir():
            try:
                validate_bundle(self.current_dir)
                return self.current_dir
            except ValueError:
                LOGGER.warning("Downloaded cache is invalid; checking baseline")
        if self.baseline_dir.is_dir():
            try:
                validate_bundle(self.baseline_dir)
                return self.baseline_dir
            except ValueError:
                LOGGER.warning("Baseline bundle is also invalid")
        return None

    def active_meta(self) -> BundleMeta | None:
        """Return metadata for the active bundle."""
        bundle = self.active_bundle_dir()
        if bundle is None:
            return None
        return read_meta(bundle)

    def bundled_firmware_version(self, env_name: str) -> str:
        """Version the active bundle's *env_name* image reports; "" when unknown.

        Bundles built before firmware version stamping carry no version. The
        result is re-read only when a bundle manifest changes on disk, so the
        sensor list and the live feed can ask on every request.
        """
        key = (env_name, _manifest_stamp(self.current_dir), _manifest_stamp(self.baseline_dir))
        if key != self._bundled_version_key:
            self._bundled_version = self._read_bundled_firmware_version(env_name)
            self._bundled_version_key = key
        return self._bundled_version

    def _read_bundled_firmware_version(self, env_name: str) -> str:
        bundle = self.active_bundle_dir()
        if bundle is None:
            return ""
        try:
            return select_environment(read_manifest(bundle), env_name).firmware_version
        except ValueError:
            LOGGER.warning("Firmware bundle at %s has no %s build", bundle, env_name)
            return ""

    def _recover_interrupted_refresh(self) -> None:
        """Undo what a refresh cut off by a power loss left behind.

        Refreshes run one at a time (the updater's), so any staging directory
        is a leftover. A ``current.old`` was cut off between the activation
        renames (without ``current``) or before its removal (with it).
        """
        if not self._cache_dir.is_dir():
            return
        for staging in self._cache_dir.glob("fw-staging-*"):
            shutil.rmtree(staging, ignore_errors=True)
        old_current = self.current_dir.with_name("current.old")
        if not old_current.is_dir():
            return
        if self.current_dir.exists():
            shutil.rmtree(old_current, ignore_errors=True)
        else:
            old_current.rename(self.current_dir)
            LOGGER.info("Restored the firmware cache from an interrupted refresh")

    def refresh(self, fetcher: GitHubReleaseFetcher | None = None) -> BundleMeta:
        """Download and activate the latest firmware bundle.

        Returns the metadata of the activated bundle.
        Raises on failure, leaving the existing cache unchanged.
        """
        if fetcher is None:
            fetcher = GitHubReleaseFetcher(self._config)
        self._recover_interrupted_refresh()

        release = fetcher.find_release()
        tag = release.tag_name
        LOGGER.info("Selected release: %s", tag)

        current_meta: BundleMeta | None = None
        if self.current_dir.is_dir():
            try:
                current_meta = read_meta(self.current_dir)
            except ValueError:
                LOGGER.warning(
                    "Current firmware cache metadata is invalid; continuing with refresh",
                    exc_info=True,
                )
        if current_meta and current_meta.tag == tag:
            try:
                validate_bundle(self.current_dir)
            except ValueError:
                # Every later refresh pins this same tag: skipping it would leave
                # a bundle the flasher refuses in place for good.
                LOGGER.warning(
                    "Cached bundle of %s fails validation; downloading it again",
                    tag,
                    exc_info=True,
                )
            else:
                LOGGER.info("Cache is already current (tag=%s). No download needed.", tag)
                return current_meta

        asset = fetcher.find_firmware_asset(release)
        asset_name = asset.name or "bundle.zip"

        self._cache_dir.mkdir(parents=True, exist_ok=True)
        staging_dir = Path(tempfile.mkdtemp(prefix="fw-staging-", dir=str(self._cache_dir)))
        target = self.current_dir
        old_current: Path | None = None
        try:
            zip_path = staging_dir / asset_name
            fetcher.download_asset(asset, zip_path)
            extract_dir = extract_bundle_archive(zip_path, staging_dir / "extracted")

            sha = dir_sha256(extract_dir)
            validate_bundle(extract_dir)

            from vibesensor.common.time_utils import utc_now_iso

            meta = BundleMeta(
                tag=tag,
                asset=asset_name,
                timestamp=utc_now_iso(),
                sha256=sha,
                source="downloaded",
            )
            write_meta(extract_dir, meta)
            # The renames below must not reach the disk before the files they
            # activate, or a power cut leaves an active bundle of empty images.
            _fsync_tree(extract_dir)

            if target.exists():
                old_current = target.with_name("current.old")
                if old_current.exists():
                    shutil.rmtree(old_current)
                target.rename(old_current)
            extract_dir.rename(target)
            _fsync_path(self._cache_dir)

            if old_current and old_current.exists():
                shutil.rmtree(old_current)

            LOGGER.info("Firmware cache updated: tag=%s, asset=%s", tag, asset_name)
            return meta
        except OSError:
            if old_current and old_current.exists() and not target.exists():
                try:
                    old_current.rename(target)
                    LOGGER.info("Restored previous firmware cache after activation failure")
                except OSError:
                    LOGGER.warning("Failed to restore previous firmware cache", exc_info=True)
            raise
        finally:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)


def refresh_cache_cli() -> None:
    """CLI entry point: refresh the firmware cache."""
    import argparse
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    parser = argparse.ArgumentParser(description="Refresh ESP firmware cache from GitHub Releases")
    parser.add_argument("--cache-dir", default="", help="Cache directory")
    parser.add_argument("--repo", default="", help="GitHub owner/repo")
    parser.add_argument("--channel", default="", help="Release channel (stable/prerelease)")
    parser.add_argument("--tag", default="", help="Pin to a specific release tag")
    args = parser.parse_args()

    config = FirmwareCacheConfig(
        cache_dir=args.cache_dir,
        firmware_repo=args.repo,
        channel=args.channel,
        pinned_tag=args.tag,
    )
    cache = FirmwareCache(config)
    try:
        meta = cache.refresh()
        print(f"Firmware cache refreshed: tag={meta.tag}, asset={meta.asset}")
        print(f"Source: {meta.source}, SHA256: {meta.sha256}")
    except (OSError, ValueError) as exc:
        print(f"ERROR: Firmware cache refresh failed: {exc}", file=sys.stderr)
        print(
            "Flashing will not work until an online update succeeds.",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    refresh_cache_cli()
