"""Guard Pi app-artifact version stamping and derivation."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests._paths import REPO_ROOT

_APP_ARTIFACTS_SCRIPT = REPO_ROOT / "infra/pi-image/pi-gen/lib/app_artifacts.sh"


def _run_git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo: Path) -> str:
    repo.mkdir()
    _run_git(repo, "init")
    _run_git(repo, "config", "user.name", "Test User")
    _run_git(repo, "config", "user.email", "test@example.com")
    _run_git(repo, "commit", "--allow-empty", "-m", "init")
    return _run_git(repo, "rev-parse", "--short=12", "HEAD")


def _run_app_artifacts_function(repo: Path, command: str) -> str:
    proc = subprocess.run(
        [
            "bash",
            "-lc",
            (f'set -euo pipefail; source "{_APP_ARTIFACTS_SCRIPT}"; REPO_ROOT="{repo}"; {command}'),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def test_compute_app_build_version_prefers_release_tag_at_head(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    _run_git(repo, "tag", "server-v2026.3.29")

    version = _run_app_artifacts_function(repo, "compute_app_build_version")

    assert version == "2026.3.29"


def test_compute_app_build_version_falls_back_to_git_sha(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    git_sha = _init_git_repo(repo)

    version = _run_app_artifacts_function(repo, "compute_app_build_version")

    assert version == f"0.0.0.dev0+g{git_sha}"
    assert len(git_sha) == 12
