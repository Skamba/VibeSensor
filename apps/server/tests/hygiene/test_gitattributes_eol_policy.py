"""Shell, unit and source files check out with LF on Windows too: a CRLF breaks them on the Pi."""

from __future__ import annotations

import subprocess

from tests._paths import REPO_ROOT

_SUFFIXES = "sh service timer yml yaml py ts tsx mjs json jsonc css html md cpp h ini toml".split()


def test_text_files_check_out_with_lf() -> None:
    paths = [*(f"x.{suffix}" for suffix in _SUFFIXES), "apps/ui/Dockerfile.dev", "Makefile"]

    attributes = subprocess.run(
        ["git", "check-attr", "text", "eol", "--", *paths],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout

    expected = [line for path in paths for line in (f"{path}: text: set", f"{path}: eol: lf")]
    assert attributes.splitlines() == expected
