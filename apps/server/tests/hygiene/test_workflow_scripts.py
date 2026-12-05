"""GitHub Actions run scripts never splice untrusted text into shell code.

``${{ ... }}`` in a ``run:`` script is pasted into the script before bash reads
it, so a commit subject, PR title or branch name placed there runs as shell
code (with the job's token). Such values reach a script only through ``env:``
or a file; the expressions allowed inline are values the workflow computes
itself (paths, versions, SHAs, matrix numbers).
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from tests._paths import REPO_ROOT

_WORKFLOW_FILES = sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")) + sorted(
    (REPO_ROOT / ".github" / "actions").glob("*/action.yml")
)
_EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
# Outputs of steps that only write values the workflow computes itself.
_TRUSTED_EXPRESSIONS = re.compile(
    r"^(?:"
    r"steps\.(?:setup-python|backend-python)\.outputs\.python-path"
    r"|steps\.version\.outputs\.(?:version|tag|bundle)"
    r"|steps\.release_source\.outputs\.sha"
    r"|steps\.bundle\.outputs\.path"
    r"|matrix\.[\w-]+"
    r"|runner\.(?:os|arch|temp)"
    r")$"
)


def _steps(document: dict[str, object]) -> list[dict[str, object]]:
    steps: list[dict[str, object]] = []
    jobs = document.get("jobs") or {}
    assert isinstance(jobs, dict)
    for job in jobs.values():
        steps.extend(job.get("steps", []))
    runs = document.get("runs") or {}
    assert isinstance(runs, dict)
    steps.extend(runs.get("steps", []))
    return steps


def _run_scripts() -> list[tuple[str, str, str]]:
    scripts = []
    for path in _WORKFLOW_FILES:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        for step in _steps(document):
            if "run" in step:
                name = str(step.get("name") or step.get("id") or "<unnamed>")
                scripts.append((path.relative_to(REPO_ROOT).as_posix(), name, str(step["run"])))
    return scripts


def test_run_scripts_interpolate_only_values_the_workflow_computes() -> None:
    scripts = _run_scripts()
    assert any(file.endswith("main-release.yml") for file, _, _ in scripts)

    untrusted = [
        f"{file} [{name}]: ${{{{ {expression.strip()} }}}}"
        for file, name, script in scripts
        for expression in _EXPRESSION.findall(script)
        if not _TRUSTED_EXPRESSIONS.match(expression.strip())
    ]

    assert untrusted == [], (
        "Pass these through env: (or a file) instead of pasting them into the script"
    )


def _release_step(step_id: str) -> str:
    document = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "main-release.yml").read_text(encoding="utf-8")
    )
    for step in _steps(document):
        if step.get("id") == step_id:
            return str(step["run"])
    raise AssertionError(f"main-release.yml has no step with id {step_id!r}")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
        },
    )


@pytest.mark.skipif(not Path("/bin/bash").exists(), reason="runs the step under bash")
def test_release_notes_keep_commit_subjects_literal(tmp_path: Path) -> None:
    """Backticks and ``$(...)`` in a commit subject (Markdown code spans are common)
    end up in the release notes as written, never run."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    marker = tmp_path / "ran"
    subject = f"Document the `touch {marker}` step and $(touch {marker}) in ${{HOME}}"
    _git(repo, "commit", "-q", "--allow-empty", "-m", "first")
    _git(repo, "tag", "server-v2026.1.1")
    _git(repo, "commit", "-q", "--allow-empty", "-m", subject)
    output = tmp_path / "github_output"
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()

    subprocess.run(
        ["bash", "-c", _release_step("changelog")],
        cwd=repo,
        check=True,
        env={**os.environ, "GITHUB_OUTPUT": str(output), "RUNNER_TEMP": str(runner_temp)},
    )

    outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
    notes = Path(outputs["path"]).read_text(encoding="utf-8")
    assert notes.startswith("## Changes\n\n")
    assert notes.splitlines()[2].endswith(f" {subject}")
    assert not marker.exists()


def _workflow_jobs() -> list[tuple[str, str, dict[str, object], dict[str, object]]]:
    """(file, job name, job, the permissions the job runs with)."""
    jobs = []
    for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job_name, job in (document.get("jobs") or {}).items():
            permissions = job.get("permissions", document.get("permissions")) or {}
            jobs.append((path.name, job_name, job, permissions))
    return jobs


def test_every_job_that_publishes_a_release_first_requires_green_ci() -> None:
    """A GitHub Release (a server release or the weekly Pi image) ships only a commit CI passed."""
    publishing = []
    ungated = []
    for file, job_name, job, permissions in _workflow_jobs():
        steps = job.get("steps", [])
        publish_at = [
            index
            for index, step in enumerate(steps)
            if "gh release create" in str(step.get("run", ""))
        ]
        if not publish_at:
            continue
        publishing.append(file)
        gate_at = [
            index
            for index, step in enumerate(steps)
            if step.get("uses") == "./.github/actions/require-green-ci"
        ]
        if not gate_at or gate_at[0] > publish_at[0]:
            ungated.append(f"{file} [{job_name}]: no gate before the release")
        elif permissions.get("actions") not in ("read", "write"):
            ungated.append(f"{file} [{job_name}]: the gate needs actions: read")

    assert {"main-release.yml", "weekly-pi-image.yml"} <= set(publishing)
    assert ungated == [], "Publish only after .github/actions/require-green-ci"
