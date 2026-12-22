"""tools/build_ui_static.py: the UI build it packages, and the record that verifies it."""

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

_IMAGE_VALIDATION = REPO_ROOT / "infra/pi-image/pi-gen/lib/image_validation.sh"
_FAKE_NPM = """#!/bin/sh
echo "npm $*" >>"$FAKE_LOG"
[ "$*" = "run build" ] || exit 0
mkdir -p dist/assets
echo ui >dist/index.html
echo js >dist/assets/app.js
"""


def _build(repo: Path, *args: str) -> list[str]:
    """Build the UI of a fake checkout; return the commands that ran."""
    (repo / "tools").mkdir(parents=True)
    script = shutil.copy(REPO_ROOT / "tools/build_ui_static.py", repo / "tools")
    (repo / "apps/ui/src").mkdir(parents=True)
    (repo / "apps/ui/src/main.ts").write_text("export {};\n", encoding="utf-8")
    stale = repo / "apps/server/vibesensor/static/stale.js"
    stale.parent.mkdir(parents=True)
    stale.touch()
    log = repo / "commands.log"
    for name, text in (
        ("npm", _FAKE_NPM),
        ("node", '#!/bin/sh\necho "node ${1##*/}" >>"$FAKE_LOG"\n'),
    ):
        path = repo / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
    env = {**os.environ, "PATH": f"{repo / 'bin'}:{os.environ['PATH']}", "FAKE_LOG": str(log)}
    # -S: its callers have no installed packages, so it may use only the standard library.
    subprocess.run([sys.executable, "-S", script, *args], env=env, check=True)
    assert not stale.exists()
    return log.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize(
    ("args", "commands"),
    [
        ([], ["node ensure_ui_bootstrap.mjs", "npm run typecheck", "npm run build"]),
        (["--skip-typecheck"], ["node ensure_ui_bootstrap.mjs", "npm run build"]),
    ],
)
def test_a_device_verifies_the_packaged_ui(
    tmp_path: Path, args: list[str], commands: list[str]
) -> None:
    assert _build(tmp_path / "repo", *args) == commands

    # A device has neither .git nor apps/ui: only the packaged assets and their record.
    device_root = tmp_path / "device"
    device_root.mkdir()
    static_dir = tmp_path / "repo/apps/server/vibesensor/static"
    details = collect_runtime_details(device_root, packaged_static=static_dir)
    assert details.assets_verified is True
    assert details.static_build_source_hash


@pytest.mark.parametrize(
    ("damage", "problem"),
    [
        (None, None),
        ("no_record", "missing UI build record"),
        ("changed_asset", "does not match the assets"),
    ],
)
def test_image_validation_requires_ui_assets_that_match_their_record(
    tmp_path: Path, damage: str | None, problem: str | None
) -> None:
    _build(tmp_path / "repo")
    rootfs = tmp_path / "rootfs"
    static_dir = (
        rootfs / "opt/VibeSensor/apps/server/.venv/lib/python3.13/site-packages/vibesensor/static"
    )
    shutil.copytree(tmp_path / "repo/apps/server/vibesensor/static", static_dir)
    if damage == "no_record":
        (static_dir / UI_BUILD_METADATA_FILE).unlink()
    elif damage == "changed_asset":
        (static_dir / "assets/app.js").write_text("changed\n", encoding="utf-8")

    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            f'. "{_IMAGE_VALIDATION}"; assert_packaged_ui_build_record "{rootfs}"',
        ],
        env={**os.environ, "REPO_ROOT": str(REPO_ROOT), "VS_PYTHON_BIN": sys.executable},
        capture_output=True,
        text=True,
        check=False,
    )

    if problem is None:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode == 1
        assert "do not match their build record" in result.stdout
        assert problem in result.stderr
