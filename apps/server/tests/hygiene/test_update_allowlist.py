"""Guard the updater allowlist wrapper that the privileged helper runs as root."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests._paths import SERVER_ROOT

_WRAPPER = SERVER_ROOT / "root-helpers" / "vibesensor_update_allowlist.sh"


def _write_tool(bin_dir: Path, name: str) -> Path:
    path = bin_dir / name
    path.write_text("#!/usr/bin/env bash\nprintf '%s\\n' \"$0 $*\"\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _run_wrapper(
    tmp_path: Path, args: list[str], *, peer_pid: str | None = "1234"
) -> subprocess.CompletedProcess[str]:
    """Run the wrapper as the privileged helper does for a caller with *peer_pid*."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("nmcli", "python3", "systemctl", "systemd-run"):
        _write_tool(bin_dir, name)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    env.pop("VIBESENSOR_PEER_PID", None)
    if peer_pid is not None:
        env["VIBESENSOR_PEER_PID"] = peer_pid
    return subprocess.run(
        ["bash", os.fspath(_WRAPPER), *args],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


# tests/updates/test_privileged_commands_allowlist.py runs every command the
# updater sends through this wrapper; this is the one form it does not send.
def test_a_connect_without_a_wait_passes(tmp_path: Path) -> None:
    result = _run_wrapper(tmp_path, ["nmcli", "connection", "up", "VibeSensor-Uplink"])

    assert result.returncode == 0, result.stderr
    assert result.stdout == f"{tmp_path / 'bin' / 'nmcli'} connection up VibeSensor-Uplink\n"


def test_update_allowlist_rejects_basename_spoofing(tmp_path: Path) -> None:
    evil_dir = tmp_path / "evil"
    evil_dir.mkdir()
    evil_nmcli = _write_tool(evil_dir, "nmcli")

    result = _run_wrapper(tmp_path, [os.fspath(evil_nmcli), "connection", "up", "x"])

    assert result.returncode == 126
    assert "is not allowed" in result.stderr
    assert result.stdout == ""


def test_update_allowlist_rejects_unexpected_subcommands(tmp_path: Path) -> None:
    result = _run_wrapper(tmp_path, ["nmcli", "general", "status"])

    assert result.returncode == 126
    assert "is not allowed" in result.stderr
    assert result.stdout == ""


def test_update_allowlist_rejects_malformed_nmcli_options(tmp_path: Path) -> None:
    for args in (
        ["nmcli", "--wait"],
        ["nmcli", "connection", "up", "VibeSensor-uplink", "passwd-file", "/etc/shadow"],
        ["nmcli", "connection", "up", "x", "passwd-file", "/proc/1/fd/../../../etc/shadow"],
        ["nmcli", "connection", "up", "VibeSensor-uplink", "passwd-file"],
    ):
        result = _run_wrapper(tmp_path, args)

        assert result.returncode == 126, args
        assert "is not allowed" in result.stderr
        assert result.stdout == ""


def test_update_allowlist_rejects_commands_outside_the_allowlist(tmp_path: Path) -> None:
    result = _run_wrapper(tmp_path, ["bash", "-c", "id"])

    assert result.returncode == 126
    assert "is not allowed" in result.stderr
    assert result.stdout == ""


def test_passwd_file_must_be_a_descriptor_of_the_requesting_process(tmp_path: Path) -> None:
    """Root's nmcli reads the passwd-file: only the caller's own descriptor (the
    server's in-memory file) qualifies, never another process's open files."""
    up = ["nmcli", "--wait", "45", "connection", "up", "VibeSensor-Uplink", "passwd-file"]

    own = _run_wrapper(tmp_path, [*up, "/proc/1234/fd/7"], peer_pid="1234")
    other_process = _run_wrapper(tmp_path, [*up, "/proc/1/fd/0"], peer_pid="1234")
    longer_pid = _run_wrapper(tmp_path, [*up, "/proc/12345/fd/7"], peer_pid="1234")
    caller_unknown = _run_wrapper(tmp_path, [*up, "/proc/1234/fd/7"], peer_pid=None)
    caller_garbage = _run_wrapper(tmp_path, [*up, "/proc/1234/fd/7"], peer_pid="1234|.*")

    assert own.returncode == 0, own.stderr
    for refused in (other_process, longer_pid, caller_unknown, caller_garbage):
        assert refused.returncode == 126
        assert "is not allowed" in refused.stderr
        assert refused.stdout == ""


@pytest.mark.parametrize(
    "args",
    [
        # Root may run python3 only as the privilege probe, never other code.
        ["python3", "-c", "import os; os.system('id')"],
        ["python3", "-c", "pass", "extra"],
        # systemctl and systemd-run only restart the server, never another unit.
        ["systemctl", "stop", "vibesensor.service"],
        ["systemctl", "restart", "ssh.service"],
        ["systemctl", "restart", "vibesensor.service", "ssh.service"],
        ["systemd-run", "--unit", "x", "--on-active=2s"]
        + ["systemctl", "restart", "vibesensor.service"],
        [
            "systemd-run",
            "--unit",
            "vibesensor-post-update-restart",
            "--on-active=2s",
            "systemctl",
            "restart",
            "vibesensor.service",
            "ssh.service",
        ],
        [
            "systemd-run",
            "--unit",
            "vibesensor-post-update-restart",
            "--on-active=2s",
            "bash",
            "-c",
            "id",
        ],
        # nmcli: only the connection and device verbs the updater uses. export
        # writes a file as root; import reads one through a VPN plugin.
        ["nmcli", "connection", "export", "VibeSensor-AP", "/etc/cron.d/x"],
        ["nmcli", "connection", "import", "type", "openvpn", "file", "/etc/shadow"],
        ["nmcli", "connection", "reload"],
        ["nmcli", "dev", "wifi", "connect", "Home", "password", "x"],
        ["nmcli", "dev", "wifi", "hotspot", "ssid", "x"],
        ["nmcli", "device", "down", "wlan0"],
    ],
    ids=" ".join,
)
def test_each_allowed_command_runs_only_as_the_updater_uses_it(
    tmp_path: Path, args: list[str]
) -> None:
    result = _run_wrapper(tmp_path, args)

    assert result.returncode == 126
    assert "is not allowed" in result.stderr
    assert result.stdout == ""
