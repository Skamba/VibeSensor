"""The Pi image build scripts: what they stamp, select, validate and hand over."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from tests._paths import REPO_ROOT

_PI_GEN = REPO_ROOT / "infra/pi-image/pi-gen"


def _write_executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def _run(command: list[str], **env: str) -> str:
    result = subprocess.run(
        command, capture_output=True, text=True, check=False, env={**os.environ, **env}
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _run_lib(lib: str, command: str, **env: str) -> str:
    """Run *command* in a strict shell that sourced lib/*lib*, as build.sh does."""
    script = f'. "{_PI_GEN}/lib/{lib}"; {command}'
    return _run(["bash", "-euo", "pipefail", "-c", script], **env)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A git checkout of nothing but the image build scripts."""
    repo = tmp_path / "repo"
    shutil.copytree(
        _PI_GEN, repo / "infra/pi-image/pi-gen", ignore=shutil.ignore_patterns(".cache", "out")
    )
    for args in (
        ["init", "-b", "main"],
        ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        + ["commit", "--allow-empty", "-m", "init"],
    ):
        _run(["git", "-C", str(repo), *args])
    return repo


def _head(repo: Path) -> str:
    return _run(["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"]).strip()


def test_the_wheel_version_is_the_release_tag_at_head_else_the_commit(checkout: Path) -> None:
    def version() -> str:
        return _run_lib(
            "app_artifacts.sh", "compute_app_build_version", REPO_ROOT=str(checkout)
        ).strip()

    assert version() == f"0.0.0.dev0+g{_head(checkout)}"
    _run(["git", "-C", str(checkout), "tag", "server-v2026.3.29"])
    assert version() == "2026.3.29"


_OLD_IMAGE = "image_2026-04-01-vibesensor-lite.zip"
_NEW_IMAGE = "image_2026-04-29-vibesensor-lite.zip"


@pytest.fixture
def run_script(checkout: Path, tmp_path: Path) -> Callable[..., str]:
    """Run one of the scripts with the steps that need Docker, Node or root replaced."""
    pi_gen = checkout / "infra/pi-image/pi-gen"
    overrides = {
        "prereqs.sh": """
            require_app_prereqs() { :; }
            require_image_prereqs() { :; }
            require_validation_prereqs() { :; }
            ensure_docker_available() { :; }
        """,
        "mirror.sh": "select_raspbian_mirror() { echo http://mirror.invalid/; }",
        "app_artifacts.sh": """
            build_app_artifacts() {
              mkdir -p "${APP_WHEEL_DIR}"; touch "${APP_WHEEL_DIR}/vibesensor-1-py3-none-any.whl"
            }
        """,
        "pi_gen_repo.sh": f"""
            prepare_pi_gen_repo() {{ :; }}
            configure_incremental_build() {{ :; }}
            run_pi_gen_build() {{
              mkdir -p "${{PI_GEN_DIR}}/deploy"
              echo old >"${{PI_GEN_DIR}}/deploy/{_OLD_IMAGE}"
              echo new >"${{PI_GEN_DIR}}/deploy/{_NEW_IMAGE}"
            }}
        """,
        "stage_assembly.sh": "prepare_pi_gen_stage() { :; }",
        "image_validation.sh": """
            validate_image_artifact() { echo "$1" >>"${OUT_DIR}/validated"; }
        """,
    }
    for lib, functions in overrides.items():
        with (pi_gen / "lib" / lib).open("a", encoding="utf-8") as file:
            file.write(f"\n{functions}\n")
    return lambda script, **env: _run(["bash", str(pi_gen / script)], **env)


def test_app_mode_stops_after_the_app_wheel(checkout: Path, run_script: Callable[..., str]) -> None:
    run_script("build.sh", BUILD_MODE="app")

    out = checkout / "infra/pi-image/pi-gen/out"
    assert [path.name for path in out.iterdir()] == ["app-artifacts"]


def test_a_build_leaves_only_its_validated_image_and_copies_it_out(
    checkout: Path, tmp_path: Path, run_script: Callable[..., str]
) -> None:
    out = checkout / "infra/pi-image/pi-gen/out"
    out.mkdir()
    for name in (_OLD_IMAGE, f"{_OLD_IMAGE}.version.txt"):
        (out / name).touch()
    release_dir = tmp_path / "release"

    run_script("build.sh", COPY_ARTIFACT_DIR=str(release_dir))

    handed_over = [_NEW_IMAGE, f"{_NEW_IMAGE}.version.txt"]
    assert sorted(path.name for path in out.glob("image_*")) == handed_over
    assert sorted(path.name for path in release_dir.iterdir()) == handed_over
    assert (release_dir / _NEW_IMAGE).read_text(encoding="utf-8") == "new\n"
    assert (out / "validated").read_text(encoding="utf-8") == f"{out / _NEW_IMAGE}\n"
    version_info = (release_dir / f"{_NEW_IMAGE}.version.txt").read_text(encoding="utf-8")
    assert f"git_sha={_head(checkout)}\n" in version_info
    assert "git_branch=main\n" in version_info
    assert f"source_artifact={_NEW_IMAGE}\n" in version_info


def test_validate_image_defaults_to_the_newest_image(
    checkout: Path, run_script: Callable[..., str]
) -> None:
    out = checkout / "infra/pi-image/pi-gen/out"
    out.mkdir()
    for name in (_NEW_IMAGE, _OLD_IMAGE):
        (out / name).touch()

    run_script("validate-image.sh")

    assert (out / "validated").read_text(encoding="utf-8") == f"{out / _NEW_IMAGE}\n"


@pytest.mark.parametrize(
    ("setarch", "setarch_calls"),
    [
        pytest.param('shift; echo setarch; exec "$@"', 2, id="32-bit-arm"),
        pytest.param("exit 1", 0, id="64-bit-only-arm"),
    ],
)
def test_pi_gen_leaves_setarch_out_where_the_cpu_runs_no_32bit_code(
    tmp_path: Path, setarch: str, setarch_calls: int
) -> None:
    common = tmp_path / "pi-gen/scripts/common"
    common.parent.mkdir(parents=True)
    # The two calls as pi-gen has them.
    common.write_text(
        'bootstrap(){\n\tsetarch linux32 capsh $CAPSH_ARG -- -c "$1"\n}\n'
        'on_chroot() {\n\tsetarch linux32 capsh $CAPSH_ARG "--chroot=/r/" -- -e "$@"\n}\n',
        encoding="utf-8",
    )
    _write_executable(tmp_path / "bin/setarch", f"#!/bin/bash\n{setarch}\n")
    _write_executable(tmp_path / "bin/capsh", '#!/bin/bash\necho "capsh $*"\n')

    output = _run_lib(
        "pi_gen_repo.sh",
        f'patch_setarch_without_32bit_support; . "{common}"; bootstrap one; on_chroot two',
        PATH=f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        PI_GEN_DIR=str(tmp_path / "pi-gen"),
        CAPSH_ARG="--drop=x",
    ).splitlines()

    assert output.count("setarch") == setarch_calls
    assert [line for line in output if line != "setarch"] == [
        "capsh --drop=x -- -c one",
        "capsh --drop=x --chroot=/r/ -- -e two",
    ]
