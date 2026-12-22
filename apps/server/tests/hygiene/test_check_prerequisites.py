"""`make doctor`: which findings stop a contributor and which only warn."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from test_support.scripts import load_script

from tests._paths import REPO_ROOT

# Each installed command with the output of its healthy version check.
_HEALTHY = {
    "python3.13 -c": "3.13.5",
    "node --version": "v26.1.0",
    "npm --version": "11.2.0",
    "shellcheck --version": "ShellCheck - shell script analysis tool\nversion: 0.10.0",
    "docker compose": "Docker Compose version v2.39.4",
    "docker info": "Server Version: 28.0.0",
    "pio --version": "PlatformIO Core, version 6.1.18",
}


@pytest.fixture
def doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., tuple[int, str]]:
    """Run the checks on a fresh checkout; an output of None is a missing command,
    and a tuple holds the output of a failing one."""
    module = load_script(REPO_ROOT / "tools/dev/check_prerequisites.py")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    (tmp_path / ".python-version").write_text("3.13.5\n", encoding="utf-8")
    (tmp_path / ".nvmrc").write_text("26\n", encoding="utf-8")

    def run(changed: dict[str, str | tuple[str] | None]) -> tuple[int, str]:
        outputs = {**_HEALTHY, **changed}
        installed = {command.split()[0] for command, out in outputs.items() if out is not None}

        def fake_run(command: list[str]) -> tuple[bool, str]:
            output = outputs[" ".join(command[:2])]
            assert output is not None
            return (False, output[0]) if isinstance(output, tuple) else (True, output)

        monkeypatch.setattr(
            module.shutil, "which", lambda name: name if name in installed else None
        )
        monkeypatch.setattr(module, "_run", fake_run)
        return module.main(), capsys.readouterr().out

    return run


def test_a_complete_machine_passes(doctor: Callable[..., tuple[int, str]]) -> None:
    code, output = doctor({})

    assert code == 0
    assert "doctor passed: " in output
    for line in ("python3.13: 3.13.5", "node: v26.1.0", "npm: 11.2.0", "shellcheck: 0.10.0"):
        assert f"[OK] {line}" in output


@pytest.mark.parametrize(
    ("changed", "code", "line"),
    [
        (
            {"python3.13 -c": "3.13.18"},
            1,
            "[FAIL] python3.13: found 3.13.18; expected 3.13.5 (see .python-version)",
        ),
        ({"python3.13 -c": None}, 1, "[FAIL] python3.13: missing"),
        ({"node --version": "v22.3.0"}, 1, "[FAIL] node: found 22.3.0; expected 26.x (see .nvmrc)"),
        ({"npm --version": ("boom",)}, 1, "[FAIL] npm: installed but unhealthy: boom"),
        ({"shellcheck --version": None}, 0, "[WARN] shellcheck: missing"),
        ({"pio --version": None}, 0, "[WARN] pio: missing"),
        (
            {"docker compose": ("docker: 'compose' is not a docker command.",)},
            0,
            "[WARN] docker compose: v2 unavailable: docker: 'compose' is not",
        ),
        (
            {"docker info": ("Cannot connect to the Docker daemon",)},
            0,
            "[WARN] docker daemon: not reachable: Cannot connect",
        ),
        (
            {"docker compose": None, "docker info": None},
            0,
            "[WARN] docker compose: unavailable because docker is missing",
        ),
    ],
)
def test_a_core_problem_fails_and_an_optional_one_warns(
    doctor: Callable[..., tuple[int, str]], changed: dict[str, object], code: int, line: str
) -> None:
    result, output = doctor(changed)

    assert result == code
    assert line in output
    assert ("doctor failed" if code else "doctor passed with warnings") in output
