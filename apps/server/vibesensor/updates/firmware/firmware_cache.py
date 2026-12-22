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

from vibesensor.common.process_settings import load_update_env_settings
from vibesensor.common.time_utils import utc_now_iso
from vibesensor.updates.firmware.firmware_bundle import (
    MANIFEST_FILE,
    BundleMeta,
    dir_sha256,
    extract_bundle_archive,
    read_manifest,
    read_meta,
    select_environment,
    validate_bundle,
    write_meta,
)
from vibesensor.updates.firmware.firmware_release_fetcher import FirmwareReleaseFetcher
from vibesensor.updates.releases.github_api import GitHubApiClient

LOGGER = logging.getLogger(__name__)

__all__ = ["FirmwareCache", "refresh_cache_cli"]

_STAGING_PREFIX = "fw-staging-"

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

    def __init__(self, cache_dir: Path) -> None:
        self._cache_dir = cache_dir
        self._bundled_version_key: tuple[str, _ManifestStamp, _ManifestStamp] | None = None
        self._bundled_version = ""

    @property
    def current_dir(self) -> Path:
        return self._cache_dir / "current"

    @property
    def baseline_dir(self) -> Path:
        return self._cache_dir / "baseline"

    @property
    def _old_current_dir(self) -> Path:
        """Where the current bundle waits while a new one takes its place."""
        return self._cache_dir / "current.old"

    def active_bundle_dir(self) -> Path | None:
        """Return the active firmware bundle directory, or None.

        Selection rules:
        1. If a validated downloaded cache exists, use it.
        2. Else if an embedded baseline exists and validates, use it.
        3. Else None.
        """
        for bundle_dir in (self.current_dir, self.baseline_dir):
            if not bundle_dir.is_dir():
                continue
            try:
                validate_bundle(bundle_dir)
            except ValueError as exc:
                LOGGER.warning("Skipping an invalid firmware bundle: %s", exc)
            else:
                return bundle_dir
        return None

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
        for staging in self._cache_dir.glob(f"{_STAGING_PREFIX}*"):
            shutil.rmtree(staging, ignore_errors=True)
        if not self._old_current_dir.is_dir():
            return
        if self.current_dir.exists():
            shutil.rmtree(self._old_current_dir, ignore_errors=True)
        else:
            self._old_current_dir.rename(self.current_dir)
            LOGGER.info("Restored the firmware cache from an interrupted refresh")

    def refresh(self, fetcher: FirmwareReleaseFetcher) -> BundleMeta:
        """Download and activate the fetcher's firmware bundle, unless it is active already.

        Returns the metadata of the activated bundle.
        Raises on failure, leaving the existing cache unchanged.
        """
        self._recover_interrupted_refresh()
        release = fetcher.find_release()
        tag = release.tag_name
        LOGGER.info("Selected release: %s", tag)
        current_meta = self._usable_current_meta(tag)
        if current_meta is not None:
            LOGGER.info("Cache is already current (tag=%s). No download needed.", tag)
            return current_meta

        asset = fetcher.find_firmware_asset(release)
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=_STAGING_PREFIX, dir=self._cache_dir, ignore_cleanup_errors=True
        ) as staging:
            zip_path = Path(staging) / asset.name
            fetcher.download_asset(asset, zip_path)
            bundle_dir = extract_bundle_archive(zip_path, Path(staging) / "extracted")
            sha256 = dir_sha256(bundle_dir)
            validate_bundle(bundle_dir)
            meta = BundleMeta(
                tag=tag,
                asset=asset.name,
                timestamp=utc_now_iso(),
                sha256=sha256,
                source="downloaded",
            )
            write_meta(bundle_dir, meta)
            self._activate(bundle_dir)
        LOGGER.info("Firmware cache updated: tag=%s, asset=%s", tag, asset.name)
        return meta

    def _usable_current_meta(self, tag: str) -> BundleMeta | None:
        """The current bundle's metadata when it is a valid bundle of release *tag*."""
        try:
            meta = read_meta(self.current_dir)
            if meta is None or meta.tag != tag:
                return None
            # Every later refresh pins this same tag: skipping an invalid bundle
            # would leave one the flasher refuses in place for good.
            validate_bundle(self.current_dir)
        except ValueError:
            LOGGER.warning(
                "The cached firmware bundle is invalid; downloading %s", tag, exc_info=True
            )
            return None
        return meta

    def _activate(self, bundle_dir: Path) -> None:
        """Make *bundle_dir* the current bundle, keeping the previous one if that fails."""
        # The renames below must not reach the disk before the files they
        # activate, or a power cut leaves an active bundle of empty images.
        _fsync_tree(bundle_dir)
        had_current = self.current_dir.exists()
        if had_current:
            if self._old_current_dir.exists():
                shutil.rmtree(self._old_current_dir)
            self.current_dir.rename(self._old_current_dir)
        try:
            bundle_dir.rename(self.current_dir)
        except OSError:
            if had_current:
                self._old_current_dir.rename(self.current_dir)
                LOGGER.info("Restored previous firmware cache after activation failure")
            raise
        _fsync_path(self._cache_dir)
        if had_current:
            shutil.rmtree(self._old_current_dir)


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

    env = load_update_env_settings()
    fetcher = FirmwareReleaseFetcher(
        repo=args.repo or env.firmware_repo,
        channel=args.channel or env.firmware_channel,
        pinned_tag=args.tag or env.firmware_pinned_tag,
        client=GitHubApiClient(token=env.github_token, context="firmware"),
    )
    cache = FirmwareCache(Path(args.cache_dir or env.firmware_cache_dir))
    try:
        meta = cache.refresh(fetcher)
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
