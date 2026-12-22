#!/usr/bin/env python3
"""Install the server wheel in a fresh venv and run the packaged smoke validator on it.

``make release-smoke`` builds the UI and the wheel first; the release workflow
passes the ones it built.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path


def _run(cmd: list[str], *, cwd: Path) -> None:
    subprocess.run(cmd, cwd=str(cwd), check=True)


def _build_server_wheel(repo_root: Path) -> Path:
    dist_dir = repo_root / "apps" / "server" / "dist"
    shutil.rmtree(dist_dir, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix="vibesensor-build-wheel-") as venv_dir:
        venv.EnvBuilder(with_pip=True).create(venv_dir)
        python = f"{venv_dir}/bin/python"
        _run(
            [python, "-m", "pip", "install", "--upgrade", "pip", "build"], cwd=repo_root
        )
        _run([python, "-m", "build", "--wheel", "apps/server/"], cwd=repo_root)
    (wheel,) = dist_dir.glob("*.whl")
    return wheel


def _smoke_test_wheel(repo_root: Path, wheel_path: Path) -> None:
    # The versions the Pi wheelhouse ships.
    constraints = repo_root / "apps" / "server" / "constraints.txt"
    with tempfile.TemporaryDirectory(prefix="vibesensor-release-smoke-") as venv_dir:
        venv.EnvBuilder(with_pip=True).create(venv_dir)
        pip_install = [f"{venv_dir}/bin/python", "-m", "pip", "install"]
        _run([*pip_install, "--upgrade", "pip"], cwd=repo_root)
        _run(
            [*pip_install, "--constraint", str(constraints), str(wheel_path)],
            cwd=repo_root,
        )
        _run(
            [
                f"{venv_dir}/bin/python",
                "-m",
                "vibesensor.updates.releases.release_validation",
                "smoke-server",
                "--config",
                "apps/server/config.dev.yaml",
                "--host",
                "127.0.0.1",
                "--port",
                "18080",
            ],
            cwd=repo_root,
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-ui-build",
        action="store_true",
        help="Reuse already-built static assets instead of rebuilding the UI.",
    )
    parser.add_argument(
        "--wheel-path",
        type=Path,
        help="Use an existing wheel instead of building apps/server/dist/*.whl.",
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[2]
    if not args.skip_ui_build:
        _run(
            [sys.executable, "tools/build_ui_static.py", "--skip-typecheck"],
            cwd=repo_root,
        )
    if args.wheel_path is None:
        wheel_path = _build_server_wheel(repo_root)
    else:
        wheel_path = (repo_root / args.wheel_path).resolve()
        if wheel_path.suffix != ".whl" or not wheel_path.is_file():
            raise RuntimeError(
                f"Wheel path does not exist or is not a .whl file: {wheel_path}"
            )
    _smoke_test_wheel(repo_root, wheel_path)


if __name__ == "__main__":
    main()
