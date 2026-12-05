"""Every ``python -m vibesensor...`` the code, units, scripts and workflows run can run.

``-m`` on a module without a main block imports it, does nothing and exits 0;
on a package without ``__main__`` it exits 1. Both went unnoticed: the
updater's firmware refresh was a silent no-op and the simulator could not
start its server.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from tests._paths import REPO_ROOT

# `-m vibesensor.x` in a shell line, or "-m", "vibesensor.x" in an argv list.
_MODULE_RUN = re.compile(r"""-m(?:["']\s*,\s*["']|\s+)(vibesensor(?:\.\w+)*)""")
_SUFFIXES = {".py", ".sh", ".template", ".service", ".yml", ".yaml", ".toml", ".mjs", ""}


def _sources() -> list[Path]:
    roots = [
        REPO_ROOT / "apps" / "server" / "vibesensor",
        REPO_ROOT / "apps" / "server" / "root-helpers",
        REPO_ROOT / "apps" / "server" / "scripts",
        REPO_ROOT / "apps" / "server" / "systemd",
        REPO_ROOT / "tools",
        REPO_ROOT / "infra" / "pi-image",
        REPO_ROOT / ".github" / "workflows",
        REPO_ROOT / ".github" / "actions",
    ]
    files = [REPO_ROOT / "Makefile", REPO_ROOT / "apps" / "server" / "pyproject.toml"]
    for root in roots:
        files.extend(
            path
            for path in root.rglob("*")
            if path.is_file() and path.suffix in _SUFFIXES and "__pycache__" not in path.parts
        )
    return files


def _module_runs() -> dict[str, list[str]]:
    runs: dict[str, list[str]] = {}
    for path in _sources():
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in _MODULE_RUN.finditer(text):
            runs.setdefault(match.group(1), []).append(path.relative_to(REPO_ROOT).as_posix())
    return runs


def _runnable(module: str) -> bool:
    spec = importlib.util.find_spec(module)
    if spec is None:
        return False
    if spec.submodule_search_locations is not None:  # a package needs __main__
        return importlib.util.find_spec(f"{module}.__main__") is not None
    assert spec.origin is not None
    source = Path(spec.origin).read_text(encoding="utf-8")
    return re.search(r"""^if __name__ == ["']__main__["']:""", source, re.MULTILINE) is not None


def test_every_module_run_with_dash_m_has_a_main() -> None:
    runs = _module_runs()
    # The scan sees the known runs (it is not silently matching nothing).
    known = {"vibesensor.updates.releases.release_validation", "vibesensor.updates.venv_slots"}
    assert known <= set(runs)

    not_runnable = {module: where for module, where in runs.items() if not _runnable(module)}

    assert not_runnable == {}


def test_a_module_without_a_main_block_is_not_runnable() -> None:
    assert not _runnable("vibesensor.app")  # a package without __main__
    assert not _runnable("vibesensor.updates.runner")  # a module without a main block
    assert _runnable("vibesensor.updates.venv_slots")
