from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from vibesensor.updates.firmware import firmware_cache as firmware_cache_module
from vibesensor.updates.firmware.firmware_bundle import read_meta, write_meta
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
    cache.current_dir.mkdir(parents=True, exist_ok=True)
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
