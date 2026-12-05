"""A pull request that changes a file the backend tests read runs those tests.

CI's ``changes`` job runs the backend suite on a pull request only when a path
matches its ``backend`` filter. A test that reads a repository file outside it
(``REPO_ROOT / ...``) would let a PR break that test unnoticed until the push
to main, whose red run then blocks the release.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

import yaml

from tests._paths import REPO_ROOT, TESTS_DIR

_REPO_PATH = re.compile(r'REPO_ROOT((?:\s*/\s*"[^"]+")+)')
_SEGMENT = re.compile(r'"([^"]+)"')


def _backend_filter() -> list[str]:
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )
    (step,) = [step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter"]
    filters = yaml.safe_load(step["with"]["filters"])
    return [str(pattern) for pattern in filters["backend"]]


def _repo_paths_read_by_tests() -> set[str]:
    paths: set[str] = set()
    for test_file in TESTS_DIR.rglob("*.py"):
        for match in _REPO_PATH.finditer(test_file.read_text(encoding="utf-8")):
            paths.add("/".join(_SEGMENT.findall(match.group(1))))
    return paths


def _covered(path: str, patterns: list[str]) -> bool:
    # A directory the tests read (to glob it) is covered when its files are.
    candidate = PurePosixPath(path, "file") if (REPO_ROOT / path).is_dir() else PurePosixPath(path)
    return any(candidate.full_match(pattern) for pattern in patterns)


def test_the_backend_filter_covers_every_repository_file_the_tests_read() -> None:
    patterns = _backend_filter()
    paths = _repo_paths_read_by_tests()
    assert "docs/protocol.md" in paths

    uncovered = sorted(path for path in paths if not _covered(path, patterns))

    assert uncovered == [], "add these to the backend filter in .github/workflows/ci.yml"
