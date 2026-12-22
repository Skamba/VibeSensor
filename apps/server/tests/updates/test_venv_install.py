"""Installing a release into a new venv slot: the live slot stays untouched until activation."""

from __future__ import annotations

import re
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from test_support.update_status import build_update_status_harness
from test_support.venv_slots import (
    PIP_CONSOLE_SCRIPT,
    add_slot,
    make_legacy_venv,
    simulate_slot_command,
)

from vibesensor.common.command_result import CommandResult
from vibesensor.common.exceptions import UpdateReleaseError
from vibesensor.updates.artifact_validation import wheel_artifact_problem
from vibesensor.updates.boot_check import HEALTH_DEADLINE_S, SERVER_APP
from vibesensor.updates.firmware.firmware_refresh import (
    FirmwareRefresher,
)
from vibesensor.updates.status.tracker import UpdateStatusTracker
from vibesensor.updates.venv_install import (
    QUICK_CHECK_BYTES_PER_S,
    SMOKE_PORT,
    SMOKE_TIMEOUT_S,
    ReleaseVenvInstaller,
    boot_deadline_s,
)
from vibesensor.updates.venv_slots import VenvSlots

RUNNING = "2025.6.14"
NEW = "2025.6.15"
WHEELHOUSE = Path("/staging/wheelhouse")


class RecordingCommands:
    """Answers commands by substring and mimics venv/pip file effects.

    The installed-version probe reports *NEW*.
    """

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.responses: list[tuple[str, CommandResult]] = []

    def set_response(self, match: str, rc: int, stdout: str = "", stderr: str = "") -> None:
        self.responses.append((match, CommandResult(rc, stdout, stderr)))

    async def run(
        self,
        args: list[str],
        *,
        timeout: float,
        phase: str,
        privileged: bool = False,
    ) -> CommandResult:
        del timeout, phase, privileged
        self.calls.append(list(args))
        joined = " ".join(args)
        for match, response in self.responses:
            if match in joined:
                return response
        if "from vibesensor import __version__" in joined:
            return CommandResult(0, f"{NEW}\n", "")
        simulate_slot_command(args)
        return CommandResult(0, "", "")

    def joined(self) -> list[str]:
        return [" ".join(call) for call in self.calls]


def _build_wheel(
    path: Path,
    *,
    version: str = NEW,
    requires_dist: tuple[str, ...] = (),
    compression: int = zipfile.ZIP_STORED,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    metadata = ["Metadata-Version: 2.1", "Name: vibesensor", f"Version: {version}"]
    metadata.extend(f"Requires-Dist: {entry}" for entry in requires_dist)
    with zipfile.ZipFile(path, "w", compression) as wheel_zip:
        wheel_zip.writestr("vibesensor/__init__.py", f"__version__ = '{version}'\n" * 64)
        wheel_zip.writestr(f"vibesensor-{version}.dist-info/METADATA", "\n".join(metadata) + "\n")
        wheel_zip.writestr(f"vibesensor-{version}.dist-info/WHEEL", "Wheel-Version: 1.0\n")
    return path


def _installer(
    tmp_path: Path,
    *,
    history_db_path: Path | None = None,
    db_corrupt: bool = False,
) -> tuple[ReleaseVenvInstaller, VenvSlots, RecordingCommands, UpdateStatusTracker]:
    slots = VenvSlots(make_legacy_venv(tmp_path / ".venv"))
    tracker = build_update_status_harness(tmp_path / "update_status.json")
    commands = RecordingCommands()
    installer = ReleaseVenvInstaller(
        commands=commands,
        status=tracker,
        slots=slots,
        smoke_config=tmp_path / "config.yaml",
        health_url="http://127.0.0.1:80/api/health",
        history_db_path=history_db_path or tmp_path / "history.db",
        db_corruption_detected=lambda: db_corrupt,
    )
    return installer, slots, commands, tracker


@pytest.fixture(autouse=True)
def _running_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("vibesensor.__version__", RUNNING)


@pytest.mark.asyncio
async def test_install_builds_and_smoke_tests_a_new_slot_beside_the_live_one(
    tmp_path: Path,
) -> None:
    installer, slots, commands, _tracker = _installer(tmp_path)
    wheel = _build_wheel(tmp_path / f"vibesensor-{NEW}-py3-none-any.whl")

    slot = await installer.install(wheel, WHEELHOUSE, NEW)

    assert slot == NEW
    # The pre-A/B venv became the active slot, untouched by the install.
    assert slots.active_slot() == RUNNING
    python = str(slots.slot_python(NEW))
    assert commands.calls == [
        [sys.executable, "-m", "venv", str(slots.slot_dir(NEW))],
        [
            python,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--find-links",
            str(WHEELHOUSE),
            f"{wheel}[esp]",
        ],
        [python, "-c", "from vibesensor import __version__; print(__version__)"],
        [
            python,
            "-m",
            "vibesensor.updates.releases.release_validation",
            "smoke-server",
            "--config",
            str(tmp_path / "config.yaml"),
            "--port",
            str(SMOKE_PORT),
            "--timeout",
            "90.0",
        ],
    ]
    new_bin = slots.slot_dir(NEW) / "bin"
    assert (new_bin / SERVER_APP).read_text() == PIP_CONSOLE_SCRIPT
    assert (new_bin / "vibesensor-server").read_text().startswith(f"#!{python} -IS\n")


@pytest.mark.asyncio
async def test_activate_switches_to_the_installed_slot_with_a_pending_boot_check(
    tmp_path: Path,
) -> None:
    installer, slots, _commands, _tracker = _installer(tmp_path)
    await installer.install(_build_wheel(tmp_path / "vibesensor.whl"), WHEELHOUSE, NEW)

    installer.activate(NEW)

    assert slots.active_slot() == NEW
    pending = slots.pending_boot()
    assert pending is not None
    assert (pending.candidate, pending.previous) == (NEW, RUNNING)
    assert pending.health_url == "http://127.0.0.1:80/api/health"
    assert pending.deadline_s == HEALTH_DEADLINE_S


def test_boot_deadline_outlasts_the_smoke_test(tmp_path: Path) -> None:
    """A version the smoke test accepted must not be reverted for starting as slowly."""
    assert boot_deadline_s(tmp_path / "missing.db") >= SMOKE_TIMEOUT_S + 30.0


@pytest.mark.asyncio
async def test_activate_gives_a_large_history_db_more_time_to_be_checked(
    tmp_path: Path,
) -> None:
    """The startup quick_check reads the whole DB; the smoke test ran on an empty one."""
    history_db = tmp_path / "history.db"
    with history_db.open("wb") as handle:
        handle.truncate(20 * QUICK_CHECK_BYTES_PER_S)  # sparse: no disk used
    installer, slots, _commands, tracker = _installer(tmp_path, history_db_path=history_db)
    await installer.install(_build_wheel(tmp_path / "vibesensor.whl"), WHEELHOUSE, NEW)

    installer.activate(NEW)

    pending = slots.pending_boot()
    assert pending is not None
    assert pending.deadline_s == HEALTH_DEADLINE_S + 20.0
    assert boot_deadline_s(tmp_path / "missing.db") == HEALTH_DEADLINE_S
    assert f"within {HEALTH_DEADLINE_S + 20.0:.0f} s of restarting" in "\n".join(
        tracker.status.log_tail
    )


@pytest.mark.parametrize("db_corrupt", [False, True])
@pytest.mark.asyncio
async def test_activate_records_whether_the_history_db_was_already_corrupt(
    tmp_path: Path, db_corrupt: bool
) -> None:
    """The boot check reverts over a corrupt DB only when the update brought the damage."""
    installer, slots, _commands, _tracker = _installer(tmp_path, db_corrupt=db_corrupt)
    await installer.install(_build_wheel(tmp_path / "vibesensor.whl"), WHEELHOUSE, NEW)

    installer.activate(NEW)

    pending = slots.pending_boot()
    assert pending is not None
    assert pending.db_corrupt_before is db_corrupt


@pytest.mark.asyncio
async def test_install_prunes_slots_older_than_the_active_one(tmp_path: Path) -> None:
    installer, slots, _commands, _tracker = _installer(tmp_path)
    slots.adopt(RUNNING)
    add_slot(slots, "2025.6.1")

    await installer.install(_build_wheel(tmp_path / "vibesensor.whl"), WHEELHOUSE, NEW)

    assert sorted(p.name for p in (slots.root / "slots").iterdir()) == [RUNNING, NEW]


@pytest.mark.parametrize(
    ("match", "rc", "stdout", "error"),
    [
        ("-m venv", 1, "", f"Could not create venv slot {NEW} (exit 1)"),
        ("pip install", 1, "", "Wheel install failed (exit 1)"),
        ("from vibesensor import", 0, "2025.6.13\n", "Installed version does not match"),
        ("smoke-server", 1, "", f"Version {NEW} failed its smoke test (exit 1)"),
    ],
)
@pytest.mark.asyncio
async def test_failed_install_removes_the_new_slot_and_keeps_the_live_one(
    tmp_path: Path,
    match: str,
    rc: int,
    stdout: str,
    error: str,
) -> None:
    installer, slots, commands, _tracker = _installer(tmp_path)
    commands.set_response(match, rc, stdout, "boom")

    with pytest.raises(UpdateReleaseError, match=re.escape(error)) as excinfo:
        await installer.install(_build_wheel(tmp_path / "vibesensor.whl"), WHEELHOUSE, NEW)

    assert excinfo.value.phase == "installing"
    assert slots.active_slot() == RUNNING
    assert not slots.slot_dir(NEW).exists()


@pytest.mark.asyncio
async def test_install_reports_a_missing_server_venv_as_an_update_failure(
    tmp_path: Path,
) -> None:
    installer = ReleaseVenvInstaller(
        commands=RecordingCommands(),
        status=build_update_status_harness(tmp_path / "update_status.json"),
        slots=VenvSlots(tmp_path / "missing" / ".venv"),
        smoke_config=tmp_path / "config.yaml",
        health_url="http://127.0.0.1:80/api/health",
        history_db_path=tmp_path / "history.db",
        db_corruption_detected=lambda: False,
    )

    with pytest.raises(UpdateReleaseError, match="Could not move") as excinfo:
        await installer.install(_build_wheel(tmp_path / "vibesensor.whl"), WHEELHOUSE, NEW)

    assert excinfo.value.phase == "installing"
    assert not (tmp_path / "missing").exists()


@pytest.mark.asyncio
async def test_install_rejects_the_active_version(tmp_path: Path) -> None:
    installer, _slots, commands, _tracker = _installer(tmp_path)

    with pytest.raises(UpdateReleaseError, match="already active"):
        await installer.install(
            _build_wheel(tmp_path / "v.whl", version=RUNNING), WHEELHOUSE, RUNNING
        )

    assert commands.calls == []


def _not_a_zip(path: Path) -> None:
    path.write_text("not a wheel", encoding="utf-8")


def _flip_compressed_bytes(path: Path) -> None:
    """Damage a member's deflate stream (a bad download) without touching the headers."""
    _build_wheel(path, compression=zipfile.ZIP_DEFLATED)
    data = bytearray(path.read_bytes())
    start = data.index(b"vibesensor/__init__.py") + len("vibesensor/__init__.py") + 5
    for i in range(start, start + 20):
        data[i] ^= 0xFF
    path.write_bytes(bytes(data))


def _mark_members_encrypted(path: Path) -> None:
    _build_wheel(path)
    data = bytearray(path.read_bytes())
    for signature, flag_at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        for match in re.finditer(re.escape(signature), bytes(data)):
            data[match.start() + flag_at] |= 1
    path.write_bytes(bytes(data))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(_not_a_zip, id="not-a-zip"),
        pytest.param(_flip_compressed_bytes, id="corrupt-compressed-data"),
        pytest.param(_mark_members_encrypted, id="encrypted-members"),
    ],
)
async def test_install_rejects_a_corrupt_wheel_before_touching_slots(
    tmp_path: Path, damage: Callable[[Path], None]
) -> None:
    installer, slots, commands, _tracker = _installer(tmp_path)
    broken = tmp_path / "broken.whl"
    damage(broken)

    with pytest.raises(UpdateReleaseError, match="Downloaded wheel is corrupt"):
        await installer.install(broken, WHEELHOUSE, NEW)

    assert commands.calls == []
    assert not slots.is_adopted()


def _wheel_with_metadata(path: Path, metadata: str) -> Path:
    with zipfile.ZipFile(path, "w") as wheel_zip:
        wheel_zip.writestr("vibesensor/__init__.py", "")
        wheel_zip.writestr(f"vibesensor-{NEW}.dist-info/METADATA", metadata)
    return path


def _wheel_with_a_flipped_byte(path: Path) -> Path:
    _build_wheel(path)
    data = bytearray(path.read_bytes())
    data[data.index(b"__version__") + 2] ^= 0xFF
    path.write_bytes(bytes(data))
    return path


def _wheel_without_metadata(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as wheel_zip:
        wheel_zip.writestr("vibesensor/__init__.py", "")
    return path


_METADATA = f"Metadata-Version: 2.1\nName: vibesensor\nVersion: {NEW}\n"


@pytest.mark.parametrize(
    ("make", "message", "detail"),
    [
        (lambda p: p, "Downloaded wheel is missing", ""),
        (
            lambda p: _build_wheel(p.with_suffix(".zip")),
            "Downloaded wheel is not a wheel",
            "",
        ),
        (
            lambda p: p.write_bytes(b"<html>proxy error</html>") and p,
            "Downloaded wheel is corrupt",
            "not a valid wheel archive",
        ),
        (_wheel_with_a_flipped_byte, "Downloaded wheel is corrupt", "CRC"),
        (_wheel_without_metadata, "Downloaded wheel is incomplete", "no dist-info"),
        (
            lambda p: _wheel_with_metadata(p, _METADATA.replace("vibesensor", "evil")),
            "Downloaded wheel metadata is invalid",
            "Name 'evil' does not match expected 'vibesensor'",
        ),
        (
            lambda p: _wheel_with_metadata(p, "Metadata-Version: 2.1\nName: vibesensor\n"),
            "Downloaded wheel metadata is invalid",
            "missing Version",
        ),
        (
            lambda p: _wheel_with_metadata(p, _METADATA + "Requires-Python: >=three\n"),
            "Downloaded wheel metadata is invalid",
            "Requires-Python",
        ),
        (
            lambda p: _build_wheel(p, requires_dist=("not a valid requirement ;;;",)),
            "Downloaded wheel metadata is invalid",
            "Requires-Dist",
        ),
    ],
)
def test_a_downloaded_wheel_that_cannot_be_installed_is_refused_with_the_reason(
    tmp_path: Path, make: Callable[[Path], Path], message: str, detail: str
) -> None:
    wheel = make(tmp_path / f"vibesensor-{NEW}-py3-none-any.whl")

    problem = wheel_artifact_problem(wheel)

    assert problem is not None
    assert problem[0] == message
    assert detail in problem[1]


def test_a_sound_server_wheel_is_accepted(tmp_path: Path) -> None:
    wheel = _build_wheel(tmp_path / "ok.whl", requires_dist=('numpy>=2; python_version>="3.11"',))

    assert wheel_artifact_problem(wheel) is None


@pytest.mark.asyncio
async def test_firmware_refresher_runs_the_cache_module_in_the_running_interpreter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The refresh fills the cache the ESP flasher reads: the configured one.
    # tests/updates/firmware/test_firmware_refresh_command.py runs the command.
    monkeypatch.setenv("VIBESENSOR_FIRMWARE_CACHE_DIR", str(tmp_path / "firmware"))
    commands = RecordingCommands()
    refresher = FirmwareRefresher(
        commands=commands,
        status=build_update_status_harness(tmp_path / "update_status.json"),
        timeout_s=30,
    )

    await refresher.refresh_esp_firmware("server-v2025.6.15")

    assert commands.calls == [
        [
            sys.executable,
            "-c",
            "from vibesensor.updates.firmware.firmware_cache import refresh_cache_cli; "
            "refresh_cache_cli()",
            "--cache-dir",
            str(tmp_path / "firmware"),
            "--tag",
            "server-v2025.6.15",
        ],
    ]
