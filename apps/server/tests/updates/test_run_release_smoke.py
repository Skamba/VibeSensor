from __future__ import annotations

import subprocess
import venv
from pathlib import Path

import pytest
from _paths import REPO_ROOT
from test_support.scripts import load_script

_SCRIPT = REPO_ROOT / "tools" / "tests" / "run_release_smoke.py"


@pytest.fixture
def commands(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """The commands the script runs in the fake checkout ``tmp_path``; a build makes its wheel."""
    lines: list[str] = []

    def fake_run(cmd: list[str], *, cwd: str, check: bool) -> subprocess.CompletedProcess[str]:
        assert (cwd, check) == (str(tmp_path), True)
        lines.append(" ".join(cmd))
        if "build --wheel" in lines[-1]:
            dist_dir = tmp_path / "apps" / "server" / "dist"
            dist_dir.mkdir(parents=True)
            (dist_dir / "vibesensor-2025.6.15-py3-none-any.whl").touch()
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(venv.EnvBuilder, "create", lambda self, path: None)
    return lines


def _main(tmp_path: Path, *args: str) -> None:
    module = load_script(_SCRIPT)
    module.__file__ = str(tmp_path / "tools" / "tests" / "run_release_smoke.py")
    module.main(list(args))


def test_builds_the_ui_and_the_wheel_then_smokes_that_wheel(
    commands: list[str], tmp_path: Path
) -> None:
    stale_wheel = tmp_path / "apps" / "server" / "dist" / "vibesensor-9999.1.1-py3-none-any.whl"
    stale_wheel.parent.mkdir(parents=True)
    stale_wheel.touch()

    _main(tmp_path)

    assert "tools/build_ui_static.py --skip-typecheck" in commands[0]
    assert any(line.endswith("-m build --wheel apps/server/") for line in commands)
    assert commands[-2].endswith("vibesensor-2025.6.15-py3-none-any.whl")
    assert " smoke-server " in commands[-1]


def test_smokes_the_given_wheel_without_building(commands: list[str], tmp_path: Path) -> None:
    wheel = tmp_path / "prebuilt.whl"
    wheel.touch()

    _main(tmp_path, "--skip-ui-build", "--wheel-path", "prebuilt.whl")

    assert len(commands) == 3  # pip upgrade, install, smoke
    assert commands[-2].endswith(str(wheel))
    assert " smoke-server " in commands[-1]


def test_rejects_a_missing_wheel(commands: list[str], tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="does not exist or is not a .whl file"):
        _main(tmp_path, "--skip-ui-build", "--wheel-path", "missing.whl")
    assert commands == []
