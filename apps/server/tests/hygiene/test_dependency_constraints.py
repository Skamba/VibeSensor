"""The shared constraints file pins what CI tests and the Pi wheelhouse ships."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from tests._paths import REPO_ROOT

_MAIN_RELEASE_SCRIPT = REPO_ROOT / "tools" / "release" / "main_release.py"
_CONSTRAINTS = REPO_ROOT / "apps" / "server" / "constraints.txt"
_PYPROJECT = REPO_ROOT / "apps" / "server" / "pyproject.toml"


def _load_main_release_module():
    spec = importlib.util.spec_from_file_location(
        "main_release_for_constraints", _MAIN_RELEASE_SCRIPT
    )
    assert spec is not None and spec.loader is not None, f"Unable to load {_MAIN_RELEASE_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _pins(text: str) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        name, _, version = line.partition("==")
        pins[canonicalize_name(name)] = version
    return pins


def test_constraints_pin_every_runtime_dependency_inside_its_declared_range() -> None:
    """A raised floor or a new dependency needs `make update-constraints`."""
    project = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))["project"]
    declared = [*project["dependencies"], *project["optional-dependencies"]["esp"]]
    pins = _pins(_CONSTRAINTS.read_text(encoding="utf-8"))

    problems = []
    for raw in declared:
        requirement = Requirement(raw)
        pinned = pins.get(canonicalize_name(requirement.name))
        if pinned is None:
            problems.append(f"{requirement.name}: not pinned")
        elif not requirement.specifier.contains(pinned, prereleases=True):
            problems.append(
                f"{requirement.name}: pinned {pinned}, declared {requirement.specifier}"
            )

    assert problems == [], "run `make update-constraints`"


def test_update_constraints_writes_the_pi_resolution_and_checks_the_host_install(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_main_release_module()
    server_dir = tmp_path / "apps" / "server"
    server_dir.mkdir(parents=True)
    (server_dir / "pyproject.toml").write_text(
        '[project]\ndependencies = ["numpy>=2"]\n'
        '[project.optional-dependencies]\nesp = ["pyserial>=3"]\n',
        encoding="utf-8",
    )
    commands: list[list[str]] = []

    def _fake_run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        command_list = [str(part) for part in command]
        commands.append(command_list)
        if "--report" in command_list:
            report = {
                "install": [
                    {"metadata": {"name": "pyserial", "version": "3.5"}},
                    {"metadata": {"name": "numpy", "version": "2.5.5"}},
                ]
            }
            Path(command_list[command_list.index("--report") + 1]).write_text(
                json.dumps(report), encoding="utf-8"
            )
        return subprocess.CompletedProcess(command_list, 0, stdout="", stderr="")

    monkeypatch.setattr(module.subprocess, "run", _fake_run)
    monkeypatch.setattr(module.sys, "executable", "/fake/python")

    assert module.main(["update-constraints", "--repo-root", str(tmp_path)]) == 0

    output = server_dir / "constraints.txt"
    assert capsys.readouterr().out.strip() == str(output)
    assert _pins(output.read_text(encoding="utf-8")) == {"numpy": "2.5.5", "pyserial": "3.5"}
    pi_resolve, host_check = commands
    assert "linux_armv7l" in pi_resolve
    assert "https://www.piwheels.org/simple" in pi_resolve
    assert pi_resolve[-2:] == ["numpy>=2", "pyserial>=3"]
    assert "linux_armv7l" not in host_check
    assert "https://www.piwheels.org/simple" not in host_check
    assert host_check[host_check.index("--constraint") + 1] == str(output)
    assert host_check[-1] == f"{server_dir}[dev,esp]"
