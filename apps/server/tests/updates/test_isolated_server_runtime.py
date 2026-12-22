from __future__ import annotations

import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml
from _paths import SERVER_ROOT

from vibesensor.updates.isolated_server_runtime import (
    build_isolated_server_config,
    build_isolated_server_env,
    build_server_subprocess_cmd,
    terminate_subprocess,
)


def test_isolated_config_moves_the_ports_and_files_away_from_the_real_server(
    tmp_path: Path,
) -> None:
    config_path = build_isolated_server_config(
        SERVER_ROOT / "config.docker.yaml",
        tmp_path,
        host="127.0.0.1",
        port=18080,
        udp_data_port=19080,
        udp_control_port=19180,
    )

    data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert data["server"] == {"host": "127.0.0.1", "port": 18080}
    assert data["udp"] == {
        "data_host": "127.0.0.1",
        "data_port": 19080,
        "control_host": "127.0.0.1",
        "control_port": 19180,
    }
    assert data["gps"]["gps_enabled"] is False
    assert (tmp_path / "data").is_dir()
    assert data["storage"]["history_db_path"] == str(tmp_path / "data/history.db")
    assert data["storage"]["app_log_path"] == str(tmp_path / "data/app.log")


def test_isolated_env_keeps_the_updater_off_the_device_venv_state_and_firmware(
    tmp_path: Path,
) -> None:
    env = build_isolated_server_env(tmp_path)

    assert env["VIBESENSOR_REPO_PATH"] == str(tmp_path)
    assert env["VIBESENSOR_UPDATE_STATE_PATH"] == str(tmp_path / "data/update_status.json")
    assert env["VIBESENSOR_FIRMWARE_CACHE_DIR"] == str(tmp_path / "firmware")


def test_build_server_subprocess_cmd_passes_the_config_then_the_device_config(
    tmp_path: Path,
) -> None:
    """The bootstrap's own behaviour is exercised by running it in the test below."""
    config_path = tmp_path / "config.yaml"
    device_config = tmp_path / "device.yaml"

    plain = build_server_subprocess_cmd(config_path)
    checked = build_server_subprocess_cmd(config_path, device_config=device_config)

    assert plain[:2] == [sys.executable, "-c"]
    assert plain[3:] == [str(config_path)]
    assert checked[3:] == [str(config_path), str(device_config)]


def test_isolated_server_fails_on_a_device_config_the_release_rejects(tmp_path: Path) -> None:
    """The smoke test fails for a config the real start would reject, before switching."""
    device_config = tmp_path / "device.yaml"
    device_config.write_text("logging:\n  history_db_path: /var/lib/x/history.db\n")
    config_path = build_isolated_server_config(
        device_config,
        tmp_path / "runtime",
        host="127.0.0.1",
        port=18080,
        udp_data_port=19080,
        udp_control_port=19180,
    )

    result = subprocess.run(
        build_server_subprocess_cmd(config_path, device_config=device_config),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode != 0
    assert "config section 'logging' is now called 'storage'" in result.stderr


@pytest.mark.parametrize(
    ("config_text", "ports", "message"),
    [
        ("- a list\n", (19080, 19180), "Expected config mapping"),
        ("server: 8000\n", (19080, 19180), "Expected config section 'server' to be a mapping"),
        ("server: {}\n", (65536, 19180), "UDP ports exceed range"),
    ],
)
def test_an_unusable_device_config_is_refused_before_the_smoke_server_starts(
    tmp_path: Path, config_text: str, ports: tuple[int, int], message: str
) -> None:
    device_config = tmp_path / "device.yaml"
    device_config.write_text(config_text, encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        build_isolated_server_config(
            device_config,
            tmp_path / "runtime",
            host="127.0.0.1",
            port=18080,
            udp_data_port=ports[0],
            udp_control_port=ports[1],
        )


def _gone(pid: int, timeout_s: float = 5.0) -> bool:
    """Whether *pid* has exited; a zombie nobody reaped has exited too."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        except FileNotFoundError:
            return True
        if stat.rsplit(")", 1)[1].split()[0] == "Z":
            return True
        time.sleep(0.05)
    return False


_STUBBORN_SERVER = """
import signal, subprocess, sys
signal.signal(signal.SIGTERM, signal.SIG_IGN)
child = subprocess.Popen(
    [sys.executable, "-c",
     "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"],
)
print(child.pid, flush=True)
child.wait()
"""


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")
def test_a_smoke_server_that_ignores_sigterm_is_killed_with_its_children() -> None:
    """A hung release candidate must not keep its port, or a worker, after the smoke check."""
    process = subprocess.Popen(
        [sys.executable, "-c", _STUBBORN_SERVER],
        stdout=subprocess.PIPE,
        text=True,
        # As start_server_subprocess starts it: its own process group.
        start_new_session=True,
    )
    assert process.stdout is not None
    with process.stdout:
        child_pid = int(process.stdout.readline())

        started = time.monotonic()
        terminate_subprocess(process, timeout_s=0.5)

    assert process.returncode == -signal.SIGKILL
    assert time.monotonic() - started < 5.0
    assert _gone(child_pid), "the server's child outlived it"
    # Terminating a server that has already exited is a no-op.
    terminate_subprocess(process)
