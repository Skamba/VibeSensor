"""The updater's firmware refresh runs the real cache CLI, not just a command line.

``FirmwareRefresher`` starts a subprocess; a command that imports the cache
module without running its CLI exits 0 having done nothing, and every update
then reports a refreshed firmware cache that was never fetched.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from test_support.update_status import build_update_status_harness

from vibesensor.common.exceptions import UpdateReleaseError
from vibesensor.updates.firmware.firmware_refresh import FirmwareRefresher
from vibesensor.updates.runner import CommandRunner, UpdateCommandExecutor


def _refresher(tmp_path: Path) -> FirmwareRefresher:
    status = build_update_status_harness(tmp_path / "update_status.json")
    return FirmwareRefresher(
        commands=UpdateCommandExecutor(runner=CommandRunner(), status=status),
        status=status,
        timeout_s=60,
    )


@pytest.mark.asyncio
async def test_a_refresh_that_cannot_reach_its_release_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A repository name without an owner fails before any network access.
    monkeypatch.setenv("VIBESENSOR_FIRMWARE_REPO", "no-owner")
    monkeypatch.setenv("VIBESENSOR_FIRMWARE_CACHE_DIR", str(tmp_path / "firmware"))

    with pytest.raises(UpdateReleaseError) as failed:
        await _refresher(tmp_path).refresh_esp_firmware("server-v2026.12.5")

    assert str(failed.value) == "ESP firmware cache refresh failed (exit 1)"
    assert failed.value.phase == "downloading"
    assert "ERROR: Firmware cache refresh failed" in failed.value.detail
    assert not (tmp_path / "firmware" / "current").exists()


def test_the_refresh_command_runs_the_cache_cli(tmp_path: Path) -> None:
    command = FirmwareRefresher.command(tmp_path / "firmware", pinned_tag="")

    completed = subprocess.run(
        [*command, "--help"], capture_output=True, text=True, timeout=60, check=False
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.startswith("usage: ")
    assert "Refresh ESP firmware cache from GitHub Releases" in completed.stdout
