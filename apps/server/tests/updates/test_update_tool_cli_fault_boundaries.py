from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from vibesensor.updates.firmware.firmware_cache import refresh_cache_cli
from vibesensor.updates.firmware.firmware_release_fetcher import FirmwareReleaseFetcher


def test_refresh_cache_cli_prints_refreshed_cache_metadata(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    cache_dir = tmp_path / "firmware-cache"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "vibesensor-fw-refresh",
            "--cache-dir",
            str(cache_dir),
            "--repo",
            "Skamba/VibeSensor",
            "--channel",
            "stable",
            "--tag",
            "server-v2026.4.4",
        ],
    )

    class _Cache:
        def __init__(self, configured_dir: Path) -> None:
            assert configured_dir == cache_dir

        def refresh(self, fetcher: FirmwareReleaseFetcher) -> object:
            assert (fetcher.repo, fetcher.channel) == ("Skamba/VibeSensor", "stable")
            assert fetcher.pinned_tag == "server-v2026.4.4"
            return SimpleNamespace(
                tag="server-v2026.4.4",
                asset="server-v2026.4.4.zip",
                source="downloaded",
                sha256="b" * 64,
            )

    monkeypatch.setattr(
        "vibesensor.updates.firmware.firmware_cache.FirmwareCache",
        _Cache,
    )

    refresh_cache_cli()

    captured = capsys.readouterr()
    assert (
        "Firmware cache refreshed: tag=server-v2026.4.4, asset=server-v2026.4.4.zip" in captured.out
    )
    assert f"Source: downloaded, SHA256: {'b' * 64}" in captured.out


def _failing_refresh_cli(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def refresh(_self: object, _fetcher: object) -> object:
        raise error

    monkeypatch.setattr(sys, "argv", ["vibesensor-fw-refresh"])
    monkeypatch.setattr("vibesensor.updates.firmware.firmware_cache.FirmwareCache.refresh", refresh)


def test_a_refresh_that_fails_exits_1_with_its_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _failing_refresh_cli(monkeypatch, OSError("network down"))

    with pytest.raises(SystemExit, match="1"):
        refresh_cache_cli()

    assert "ERROR: Firmware cache refresh failed: network down" in capsys.readouterr().err


def test_a_programming_error_in_the_refresh_surfaces(monkeypatch: pytest.MonkeyPatch) -> None:
    _failing_refresh_cli(monkeypatch, AssertionError("programmer bug"))

    with pytest.raises(AssertionError, match="programmer bug"):
        refresh_cache_cli()
