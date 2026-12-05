"""Guard the UI build record a Pi image ships, which drives ``assets_verified``."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests._paths import REPO_ROOT
from vibesensor.updates.status.runtime_details import (
    UI_BUILD_METADATA_FILE,
    collect_runtime_details,
)

_APP_ARTIFACTS_SCRIPT = REPO_ROOT / "infra/pi-image/pi-gen/lib/app_artifacts.sh"
_IMAGE_VALIDATION = REPO_ROOT / "infra/pi-image/pi-gen/lib/image_validation.sh"
_BUILD_UI_STATIC = REPO_ROOT / "tools/build_ui_static.py"

_FAKE_NPM = """#!/usr/bin/env bash
set -euo pipefail
if [ "$1 $2" = "run build" ]; then
  mkdir -p dist/assets
  printf '<!doctype html>\\n' >dist/index.html
  printf 'console.log("ui")\\n' >dist/assets/app.js
fi
"""


def _bash(script: str, *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", f"set -euo pipefail; {script}"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def _build_ui_bundle_in(repo: Path, tmp_path: Path) -> Path:
    """Run the image build's build_ui_bundle against a fake npm; return the synced static dir."""
    shutil.copy(_BUILD_UI_STATIC, repo / "tools" / "build_ui_static.py")
    ui_dir = repo / "apps" / "ui"
    (ui_dir / "node_modules").mkdir(parents=True)
    (ui_dir / "src").mkdir()
    (ui_dir / "src" / "main.ts").write_text("export {};\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "npm").write_text(_FAKE_NPM, encoding="utf-8")
    (bin_dir / "npm").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    result = _bash(
        f'source "{_APP_ARTIFACTS_SCRIPT}"; REPO_ROOT="{repo}"; FORCE_UI_BUILD=1; '
        f'UI_HASH_FILE="{tmp_path / "ui-build.hash"}"; VS_PYTHON_BIN="{sys.executable}"; '
        "build_ui_bundle",
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return repo / "apps" / "server" / "vibesensor" / "static"


def test_image_ui_bundle_ships_a_record_the_device_verifies(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    static_dir = _build_ui_bundle_in(repo, tmp_path)

    assert (static_dir / "index.html").is_file()
    assert (static_dir / UI_BUILD_METADATA_FILE).is_file()
    # A device has neither .git nor apps/ui: only the packaged assets and their record.
    device_root = tmp_path / "device"
    device_root.mkdir()
    details = collect_runtime_details(device_root, packaged_static=static_dir)
    assert details.assets_verified is True
    assert details.static_build_source_hash


def _rootfs_with_static(tmp_path: Path, static_dir: Path) -> Path:
    root = tmp_path / "rootfs"
    site_static = (
        root / "opt/VibeSensor/apps/server/.venv/lib/python3.13/site-packages/vibesensor/static"
    )
    shutil.copytree(static_dir, site_static)
    return site_static


def _validate_rootfs(root: Path) -> subprocess.CompletedProcess[str]:
    return _bash(
        f'source "{_IMAGE_VALIDATION}"; REPO_ROOT="{REPO_ROOT}"; '
        f'VS_PYTHON_BIN="{sys.executable}"; assert_packaged_ui_build_record "{root}"'
    )


def test_image_validation_accepts_the_record_the_image_build_writes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    _rootfs_with_static(tmp_path, _build_ui_bundle_in(repo, tmp_path))

    result = _validate_rootfs(tmp_path / "rootfs")

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("damage", ["no_record", "changed_asset"])
def test_image_validation_rejects_unverifiable_ui_assets(tmp_path: Path, damage: str) -> None:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    site_static = _rootfs_with_static(tmp_path, _build_ui_bundle_in(repo, tmp_path))
    if damage == "no_record":
        (site_static / UI_BUILD_METADATA_FILE).unlink()
    else:
        (site_static / "assets" / "app.js").write_text("changed\n", encoding="utf-8")

    result = _validate_rootfs(tmp_path / "rootfs")

    assert result.returncode == 1
    assert "do not match their build record" in result.stdout
    expected = "missing UI build record" if damage == "no_record" else "does not match the assets"
    assert expected in result.stderr
