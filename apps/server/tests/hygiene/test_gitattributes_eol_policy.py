"""Shell, unit and source files check out with LF on Windows too: a CRLF breaks them on the Pi."""

from __future__ import annotations

import subprocess

import pytest

from tests._paths import REPO_ROOT


@pytest.mark.parametrize(
    "path",
    [
        "x.sh",
        "x.service",
        "x.timer",
        "x.yml",
        "x.yaml",
        "x.py",
        "x.ts",
        "x.tsx",
        "x.mjs",
        "x.json",
        "x.jsonc",
        "x.css",
        "x.html",
        "x.md",
        "x.cpp",
        "x.h",
        "x.ini",
        "x.toml",
        "apps/ui/Dockerfile.dev",
        "Makefile",
    ],
)
def test_text_files_check_out_with_lf(path: str) -> None:
    attributes = subprocess.run(
        ["git", "check-attr", "text", "eol", "--", path],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout

    assert attributes == f"{path}: text: set\n{path}: eol: lf\n"
