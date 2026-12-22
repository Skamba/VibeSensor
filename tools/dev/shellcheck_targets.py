#!/usr/bin/env python3
"""Print the tracked shell scripts and templates that ShellCheck covers."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SHELL_SHEBANG_RE = re.compile(rb"#!.*\b(?:ba|da|k|z)?sh\b")


def _is_shell(rel_path: str, mode: str) -> bool:
    if rel_path.startswith(".githooks/") or rel_path.endswith((".sh", ".sh.template")):
        return True
    return mode == "100755" and bool(
        _SHELL_SHEBANG_RE.match((ROOT / rel_path).read_bytes())
    )


def main() -> None:
    listing = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "--stage"],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    ).stdout
    for line in listing.splitlines():
        metadata, _, rel_path = line.partition("\t")
        # A file deleted but not yet staged is still listed.
        if (ROOT / rel_path).is_file() and _is_shell(rel_path, metadata.split()[0]):
            print(rel_path)


if __name__ == "__main__":
    main()
