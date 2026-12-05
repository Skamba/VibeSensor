from __future__ import annotations

import io
import json
import os
import zipfile
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from test_support.firmware_bundles import write_firmware_bundle

from vibesensor.updates.firmware import firmware_cache as firmware_cache_module
from vibesensor.updates.firmware.firmware_bundle import read_meta, validate_bundle, write_meta
from vibesensor.updates.firmware.firmware_cache import FirmwareCache
from vibesensor.updates.firmware.firmware_types import BundleMeta, FirmwareCacheConfig
from vibesensor.updates.releases.github_api import GitHubApiAssetRecord, GitHubApiReleaseRecord


def _make_cache(tmp_path: Path) -> FirmwareCache:
    return FirmwareCache(
        FirmwareCacheConfig(
            cache_dir=str(tmp_path / "firmware-cache"),
            firmware_repo="Skamba/VibeSensor",
        )
    )


def _release(tag_name: str) -> GitHubApiReleaseRecord:
    return GitHubApiReleaseRecord(
        tag_name=tag_name,
        draft=False,
        prerelease=False,
        assets=[GitHubApiAssetRecord(name=f"{tag_name}.zip", url="https://example.com/fw.zip")],
    )


def _write_current_bundle(cache: FirmwareCache, *, tag: str) -> None:
    write_firmware_bundle(cache.current_dir)
    (cache.current_dir / "marker.txt").write_text(tag, encoding="utf-8")
    write_meta(
        cache.current_dir,
        BundleMeta(
            tag=tag,
            asset=f"{tag}.zip",
            timestamp="2026-01-01T00:00:00Z",
            sha256=f"sha-{tag}",
            source="downloaded",
        ),
    )


def test_refresh_download_failure_preserves_current_bundle(tmp_path: Path) -> None:
    cache = _make_cache(tmp_path)
    _write_current_bundle(cache, tag="old-tag")

    release = _release("new-tag")
    asset = release.assets[0]
    fetcher = MagicMock()
    fetcher.find_release.return_value = release
    fetcher.find_firmware_asset.return_value = asset
    fetcher.download_asset.side_effect = OSError("download failed")

    with pytest.raises(OSError, match="download failed"):
        cache.refresh(fetcher=fetcher)

    assert (cache.current_dir / "marker.txt").read_text(encoding="utf-8") == "old-tag"
    assert read_meta(cache.current_dir).tag == "old-tag"
    assert not (cache.current_dir.parent / "current.old").exists()
    assert fetcher.download_asset.call_count == 1


def test_refresh_restores_previous_bundle_after_activation_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache = _make_cache(tmp_path)
    _write_current_bundle(cache, tag="old-tag")

    release = _release("new-tag")
    asset = release.assets[0]
    fetcher = MagicMock()
    fetcher.find_release.return_value = release
    fetcher.find_firmware_asset.return_value = asset
    fetcher.download_asset.side_effect = lambda _asset, dest: dest.write_bytes(b"bundle-bytes")

    extracted_dirs: list[Path] = []

    def fake_extract_bundle_archive(_zip_path: Path, dest: Path) -> Path:
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "marker.txt").write_text("new-tag", encoding="utf-8")
        extracted_dirs.append(dest)
        return dest

    monkeypatch.setattr(
        firmware_cache_module, "extract_bundle_archive", fake_extract_bundle_archive
    )
    monkeypatch.setattr(firmware_cache_module, "validate_bundle", lambda _path: None)
    monkeypatch.setattr(firmware_cache_module, "dir_sha256", lambda _path: "sha-new")

    real_rename = Path.rename

    def fake_rename(self: Path, target: str | Path) -> Path:
        if extracted_dirs and self == extracted_dirs[0] and Path(target) == cache.current_dir:
            raise OSError("activation failed")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", fake_rename)

    with pytest.raises(OSError, match="activation failed"):
        cache.refresh(fetcher=fetcher)

    assert (cache.current_dir / "marker.txt").read_text(encoding="utf-8") == "old-tag"
    assert read_meta(cache.current_dir).tag == "old-tag"
    assert not (cache.current_dir.parent / "current.old").exists()
    assert extracted_dirs and not extracted_dirs[0].exists()


@pytest.mark.parametrize("cut_after", ["first_rename", "second_rename"])
def test_a_refresh_cleans_up_after_one_cut_off_by_a_power_loss(
    tmp_path: Path, cut_after: str
) -> None:
    """A power cut skips the refresh's own cleanup: a half-downloaded staging
    directory stays, and one during activation leaves current.old, with or
    without current. The next refresh, even with nothing to download, puts
    that right."""
    cache = _make_cache(tmp_path)
    _write_current_bundle(cache, tag="old-tag")
    cache_dir = cache.current_dir.parent
    if cut_after == "first_rename":
        cache.current_dir.rename(cache_dir / "current.old")
    else:
        (cache_dir / "current.old").mkdir()
        (cache_dir / "current.old" / "marker.txt").write_text("older-tag", encoding="utf-8")
    staging = cache_dir / "fw-staging-k3j2"
    staging.mkdir()
    (staging / "new-tag.zip").write_bytes(b"\0" * 1024)

    fetcher = MagicMock()
    fetcher.find_release.return_value = _release("old-tag")

    meta = cache.refresh(fetcher=fetcher)

    assert meta.tag == "old-tag"
    assert (cache.current_dir / "marker.txt").read_text(encoding="utf-8") == "old-tag"
    assert sorted(path.name for path in cache_dir.iterdir()) == ["current"]
    fetcher.download_asset.assert_not_called()


class _ReleaseServer:
    """The fetcher's view of one GitHub release whose asset is a zipped bundle."""

    def __init__(self, tag: str, bundle_zip: bytes) -> None:
        self.release = _release(tag)
        self.bundle_zip = bundle_zip
        self.downloads = 0

    def find_release(self) -> GitHubApiReleaseRecord:
        return self.release

    def find_firmware_asset(self, release: GitHubApiReleaseRecord) -> GitHubApiAssetRecord:
        return release.assets[0]

    def download_asset(self, asset: GitHubApiAssetRecord, dest: Path) -> Path:
        self.downloads += 1
        dest.write_bytes(self.bundle_zip)
        return dest


def _zipped_bundle(tmp_path: Path, *, break_segment: bool = False) -> bytes:
    source = tmp_path / "release-bundle"
    write_firmware_bundle(source)
    if break_segment:
        manifest = json.loads((source / "flash.json").read_text(encoding="utf-8"))
        manifest["environments"][0]["segments"][0]["offset"] = "bootloader"
        (source / "flash.json").write_text(json.dumps(manifest), encoding="utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(source).as_posix())
    return buffer.getvalue()


def _damaged(archive: bytes) -> bytes:
    """The first member's compressed data damaged, its headers intact."""
    data = bytearray(archive)
    start = 30 + int.from_bytes(data[26:28], "little") + int.from_bytes(data[28:30], "little")
    for i in range(start + 2, start + 12):
        data[i] ^= 0xFF
    return bytes(data)


def test_a_refresh_activates_the_new_release_and_skips_it_once_current(tmp_path: Path) -> None:
    cache = _make_cache(tmp_path)
    _write_current_bundle(cache, tag="old-tag")
    server = _ReleaseServer("new-tag", _zipped_bundle(tmp_path))

    meta = cache.refresh(fetcher=server)  # type: ignore[arg-type]
    again = cache.refresh(fetcher=server)  # type: ignore[arg-type]

    assert meta.tag == "new-tag"
    assert again == meta
    assert server.downloads == 1
    assert validate_bundle(cache.current_dir).environments[0].name == "m5stack_atom"
    assert read_meta(cache.current_dir) == meta
    assert sorted(p.name for p in cache.current_dir.parent.iterdir()) == ["current"]


@pytest.mark.parametrize(
    "bundle",
    [
        pytest.param(lambda tmp: _zipped_bundle(tmp, break_segment=True), id="broken-segment"),
        pytest.param(lambda tmp: _zipped_bundle(tmp)[:200], id="truncated-download"),
        pytest.param(lambda tmp: _damaged(_zipped_bundle(tmp)), id="damaged-download"),
    ],
)
def test_a_bad_release_leaves_the_current_bundle_in_place(
    tmp_path: Path, bundle: Callable[[Path], bytes]
) -> None:
    cache = _make_cache(tmp_path)
    _write_current_bundle(cache, tag="old-tag")

    with pytest.raises(ValueError):
        cache.refresh(fetcher=_ReleaseServer("new-tag", bundle(tmp_path)))  # type: ignore[arg-type]

    assert read_meta(cache.current_dir).tag == "old-tag"  # type: ignore[union-attr]
    assert sorted(p.name for p in cache.current_dir.parent.iterdir()) == ["current"]


def test_a_damaged_bundle_of_the_current_release_is_downloaded_again(tmp_path: Path) -> None:
    """A bundle the flasher refuses (here an image emptied, as a power cut right
    after activation can leave it) is not "already current": every later
    refresh pins the same tag, so skipping it would leave it broken for good."""
    cache = _make_cache(tmp_path)
    server = _ReleaseServer("new-tag", _zipped_bundle(tmp_path))
    cache.refresh(fetcher=server)  # type: ignore[arg-type]
    (cache.current_dir / "m5stack_atom" / "firmware.bin").write_bytes(b"")
    assert cache.active_bundle_dir() is None

    meta = cache.refresh(fetcher=server)  # type: ignore[arg-type]

    assert server.downloads == 2
    assert meta.tag == "new-tag"
    assert cache.active_bundle_dir() == cache.current_dir
    assert sorted(p.name for p in cache.current_dir.parent.iterdir()) == ["current"]


def test_a_refresh_flushes_the_new_bundle_to_disk_before_activating_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rename that activates the bundle must not reach the disk before the
    files it names, or a power cut leaves an active bundle of empty images."""
    cache = _make_cache(tmp_path)
    synced: list[str] = []
    real_fsync = os.fsync

    def _recording_fsync(fd: int) -> None:
        synced.append(os.readlink(f"/proc/self/fd/{fd}"))
        real_fsync(fd)

    real_rename = Path.rename
    synced_at_activation: list[str] = []

    def _recording_rename(self: Path, target: Path) -> Path:
        if Path(target) == cache.current_dir:
            synced_at_activation.extend(synced)
        return real_rename(self, target)

    monkeypatch.setattr(os, "fsync", _recording_fsync)
    monkeypatch.setattr(Path, "rename", _recording_rename)

    cache.refresh(fetcher=_ReleaseServer("new-tag", _zipped_bundle(tmp_path)))  # type: ignore[arg-type]

    activated = {
        path.relative_to(cache.current_dir).as_posix()
        for path in cache.current_dir.rglob("*")
        if path.is_file()
    }
    flushed_before = {
        path.split("/extracted/", 1)[1] for path in synced_at_activation if "/extracted/" in path
    }
    assert "m5stack_atom/firmware.bin" in activated
    assert activated <= flushed_before
    # Then the rename itself: the cache directory is flushed after it.
    assert synced[len(synced_at_activation) :] == [str(cache.current_dir.parent)]
