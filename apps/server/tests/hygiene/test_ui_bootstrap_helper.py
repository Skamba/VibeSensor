"""UI dependency bootstrap: ``npm ci`` runs only when the lockfile changed since the last one."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests._paths import REPO_ROOT

_UI_BOOTSTRAP_HELPER = REPO_ROOT / "tools" / "ui" / "ensure_ui_bootstrap.mjs"
_UI_DEV_SCRIPT = REPO_ROOT / "apps" / "ui" / "dev-docker.sh"
_FAKE_NPM = """#!/bin/sh
echo "$*" >>"$FAKE_NPM_LOG"
[ "$*" != ci ] || mkdir -p node_modules
"""


@dataclass
class _UiCheckout:
    root: Path

    @property
    def lock_hash(self) -> str:
        return hashlib.sha256((self.root / "package-lock.json").read_bytes()).hexdigest()

    @property
    def marker(self) -> Path:
        return self.root / ".npm-ci-lock.sha256"

    def run(self, *command: str) -> tuple[str, list[str]]:
        """Run *command* here with a fake npm; return its output and the npm commands it ran."""
        bin_dir = self.root.parent / "bin"
        bin_dir.mkdir()
        (bin_dir / "npm").write_text(_FAKE_NPM, encoding="utf-8")
        (bin_dir / "npm").chmod(0o755)
        log = self.root.parent / "npm.log"
        log.touch()
        env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_NPM_LOG": str(log),
        }
        result = subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True)
        assert (result.returncode, result.stderr) == (0, "")
        return result.stdout, log.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def ui(tmp_path: Path) -> _UiCheckout:
    root = tmp_path / "ui"
    root.mkdir()
    (root / "package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")
    return _UiCheckout(root)


def test_first_run_installs_and_records_the_lock_hash(ui: _UiCheckout) -> None:
    _output, npm_commands = ui.run("node", str(_UI_BOOTSTRAP_HELPER), "--log-prefix", "[test]")

    assert npm_commands == ["ci"]
    assert ui.marker.read_text(encoding="utf-8").strip() == ui.lock_hash


def test_a_current_install_is_left_alone(ui: _UiCheckout) -> None:
    (ui.root / "node_modules").mkdir()
    ui.marker.write_text(f"{ui.lock_hash}\n", encoding="utf-8")

    output, npm_commands = ui.run("node", str(_UI_BOOTSTRAP_HELPER))

    assert npm_commands == []
    assert (
        "[ui:bootstrap] Skipping npm ci because node_modules and package-lock marker are current."
        in output
    )


def test_a_changed_lockfile_installs_again(ui: _UiCheckout) -> None:
    (ui.root / "node_modules").mkdir()
    ui.marker.write_text("stale-hash\n", encoding="utf-8")

    _output, npm_commands = ui.run("node", str(_UI_BOOTSTRAP_HELPER))

    assert npm_commands == ["ci"]
    assert ui.marker.read_text(encoding="utf-8").strip() == ui.lock_hash


def test_check_mode_only_reports(ui: _UiCheckout) -> None:
    output, npm_commands = ui.run("node", str(_UI_BOOTSTRAP_HELPER), "--check")

    assert npm_commands == []
    assert json.loads(output) == {
        "needs_npm_ci": True,
        "lock_hash": ui.lock_hash,
        "current_lock_hash": "",
        "node_modules_exists": False,
    }


def test_the_docker_dev_script_bootstraps_then_starts_vite_with_its_arguments(
    ui: _UiCheckout,
) -> None:
    _output, npm_commands = ui.run("sh", str(_UI_DEV_SCRIPT), "--host", "0.0.0.0", "--port", "5173")

    assert npm_commands == ["ci", "run dev -- --host 0.0.0.0 --port 5173"]
