"""The manual Pi install script checks the Python version and installs the tested dependencies."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from tests._paths import SERVER_ROOT

# Every command the script runs before the venv's own python takes over. The
# fake venv has a pip that logs its arguments and exits with $PIP_EXIT.
_FAKES = {
    "sudo": '[ "$1" != -u ] || shift 2\nexec "$@"',
    "apt-get": "exit 0",
    "python3": """
case "$1 $2" in
  "-c "*) echo "$PYTHON_VERSION" ;;
  "-m venv")
    mkdir -p "$3/bin"
    printf '#!/bin/sh\\necho "$*" >>"$PIP_LOG"\\nexit "$PIP_EXIT"\\n' >"$3/bin/pip"
    chmod +x "$3/bin/pip" ;;
  *) echo "unexpected python3 $*" >&2; exit 99 ;;
esac""",
}


def _install(
    tmp_path: Path, *, python_version: str, pip_exit: int = 0
) -> tuple[subprocess.CompletedProcess[str], list[str], Path]:
    """Run install_pi.sh in a copy of the server; return its result, the pip calls and the copy."""
    server_root = tmp_path / "server"
    (server_root / "scripts").mkdir(parents=True)
    script = shutil.copy(SERVER_ROOT / "scripts/install_pi.sh", server_root / "scripts")
    shutil.copy(SERVER_ROOT / "pyproject.toml", server_root)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in _FAKES.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    pip_log = tmp_path / "pip.log"
    pip_log.touch()
    result = subprocess.run(
        ["bash", script],
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "PYTHON_VERSION": python_version,
            "PIP_LOG": str(pip_log),
            "PIP_EXIT": str(pip_exit),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, pip_log.read_text(encoding="utf-8").splitlines(), server_root


def test_a_python_below_the_supported_floor_stops_before_the_venv(tmp_path: Path) -> None:
    result, pip_calls, server_root = _install(tmp_path, python_version="3.12.9")

    assert result.returncode == 1
    assert "requires python3 >= 3.13" in result.stderr
    assert "docs/runtime_support_matrix.md" in result.stderr
    assert pip_calls == []
    assert not (server_root / ".venv").exists()


def test_a_failing_pip_stops_the_install_with_its_exit_code(tmp_path: Path) -> None:
    result, pip_calls, _server_root = _install(tmp_path, python_version="3.13.4", pip_exit=41)

    assert result.returncode == 41
    assert pip_calls == ["install --upgrade pip"]


def test_the_venv_gets_the_dependency_versions_ci_tested(tmp_path: Path) -> None:
    """The pins of ``constraints.txt``, as in CI and the release wheelhouse, not
    whatever the declared ranges resolve to today."""
    result, pip_calls, server_root = _install(tmp_path, python_version="3.13.4")

    assert result.returncode != 0  # stops at the venv's own python, which the fake lacks
    assert pip_calls == [
        "install --upgrade pip",
        f"install --constraint {server_root / 'constraints.txt'} -e {server_root}",
    ]
