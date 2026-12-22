#!/usr/bin/env python3
"""Check local development prerequisites and workflow availability."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str
    message: str


def _run(command: list[str]) -> tuple[bool, str]:
    """Whether *command* succeeded, and what it printed."""
    try:
        proc = subprocess.run(
            command,
            cwd=ROOT,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
    except OSError as exc:
        return False, str(exc)
    return proc.returncode == 0, proc.stdout.strip()


def _first_line(text: str) -> str:
    return text.splitlines()[0].strip() if text else ""


def _check_python(expected: str) -> CheckResult:
    """The repo venv, or before `make setup` the interpreter it would be made with."""
    candidate = str(ROOT / ".venv" / "bin" / "python")
    if not Path(candidate).exists():
        candidate = f"python{expected.rpartition('.')[0]}"
        if shutil.which(candidate) is None:
            return CheckResult(
                candidate, "FAIL", f"missing (expected {expected} from .python-version)"
            )
    ok, output = _run(
        [candidate, "-c", "import platform; print(platform.python_version())"]
    )
    if not ok:
        return CheckResult(
            candidate, "FAIL", f"unable to read version: {_first_line(output)}"
        )
    if output != expected:
        return CheckResult(
            candidate,
            "FAIL",
            f"found {output}; expected {expected} (see .python-version)",
        )
    return CheckResult(candidate, "OK", f"{output} (matches .python-version)")


def _check_node(expected_major: str) -> CheckResult:
    if shutil.which("node") is None:
        return CheckResult(
            "node", "FAIL", f"missing (expected {expected_major}.x from .nvmrc)"
        )
    ok, output = _run(["node", "--version"])
    if not ok:
        return CheckResult(
            "node", "FAIL", f"unable to read version: {_first_line(output)}"
        )
    actual = output.lstrip("v").strip()
    if not actual.startswith(f"{expected_major}."):
        return CheckResult(
            "node",
            "FAIL",
            f"found {actual}; expected {expected_major}.x (see .nvmrc)",
        )
    return CheckResult("node", "OK", f"v{actual} (matches .nvmrc)")


def _check_tool(
    command: str, *, problem_status: str, missing: str, version_pattern: str
) -> CheckResult:
    """Whether *command* is installed and runs; reports the version it prints."""
    if shutil.which(command) is None:
        return CheckResult(command, problem_status, missing)
    ok, output = _run([command, "--version"])
    if not ok:
        return CheckResult(
            command, problem_status, f"installed but unhealthy: {_first_line(output)}"
        )
    match = re.search(version_pattern, output, re.IGNORECASE | re.MULTILINE)
    return CheckResult(command, "OK", match.group(1) if match else _first_line(output))


def _check_docker() -> list[CheckResult]:
    if shutil.which("docker") is None:
        return [
            CheckResult(
                "docker", "WARN", "missing (Docker quick-start/dev mode unavailable)"
            ),
            CheckResult(
                "docker compose", "WARN", "unavailable because docker is missing"
            ),
        ]
    compose_ok, compose = _run(["docker", "compose", "version"])
    daemon_ok, daemon = _run(["docker", "info"])
    return [
        CheckResult("docker", "OK", "installed"),
        CheckResult("docker compose", "OK", _first_line(compose))
        if compose_ok
        else CheckResult(
            "docker compose", "WARN", f"v2 unavailable: {_first_line(compose)}"
        ),
        CheckResult("docker daemon", "OK", "reachable")
        if daemon_ok
        else CheckResult(
            "docker daemon", "WARN", f"not reachable: {_first_line(daemon)}"
        ),
    ]


def main() -> int:
    expected_python = (ROOT / ".python-version").read_text(encoding="utf-8").strip()
    expected_node = (ROOT / ".nvmrc").read_text(encoding="utf-8").strip()

    sections = {
        "Core development prerequisites:": [
            _check_python(expected_python),
            _check_node(expected_node),
            _check_tool(
                "npm",
                problem_status="FAIL",
                missing="missing",
                version_pattern=r"([0-9.]+)",
            ),
        ],
        "Local CI parity prerequisites:": [
            _check_tool(
                "shellcheck",
                problem_status="WARN",
                missing="missing (required for make shell-lint and local shell-lint CI parity)",
                version_pattern=r"^version: (.*)$",
            )
        ],
        "Docker workflow availability:": _check_docker(),
        "Firmware workflow availability:": [
            _check_tool(
                "pio",
                problem_status="WARN",
                missing="missing (only needed for firmware work)",
                version_pattern=r"\bversion\s+([0-9.]+)",
            )
        ],
    }
    for title, results in sections.items():
        print(title)
        for result in results:
            print(f"  [{result.status}] {result.name}: {result.message}")
        print()

    statuses = {result.status for results in sections.values() for result in results}
    if "FAIL" in statuses:
        print(
            "doctor failed: fix the core development prerequisites above before continuing."
        )
        return 1
    if "WARN" in statuses:
        print(
            "doctor passed with warnings: the native Python + Vite workflow is available, but some optional paths are not ready."
        )
    else:
        print("doctor passed: the native and Docker development workflows are ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
