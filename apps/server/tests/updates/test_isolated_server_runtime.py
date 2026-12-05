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


def test_build_isolated_server_config_rewrites_runtime_paths_and_copies_seed_data(
    tmp_path: Path,
) -> None:
    seed_dir = tmp_path / "seed-data"
    seed_dir.mkdir()
    seed_vehicle_path = seed_dir / "vehicle_configurations" / "brand" / "family" / "GEN.json"
    seed_vehicle_path.parent.mkdir(parents=True)
    seed_vehicle_path.write_text("[]\n", encoding="utf-8")
    runtime_root = tmp_path / "runtime"

    result = build_isolated_server_config(
        SERVER_ROOT / "config.docker.yaml",
        runtime_root,
        host="127.0.0.1",
        port=18080,
        udp_data_port=19080,
        udp_control_port=19180,
        config_name="shard.yaml",
        data_seed_dir=seed_dir,
    )

    assert result.root == runtime_root
    assert result.config_path == runtime_root / "shard.yaml"
    assert result.data_dir == runtime_root / "data"
    assert result.data_dir.is_dir()
    assert (result.data_dir / "vehicle_configurations" / "brand" / "family" / "GEN.json").read_text(
        encoding="utf-8"
    ) == "[]\n"
    assert seed_vehicle_path.read_text(encoding="utf-8") == "[]\n"

    data = yaml.safe_load(result.config_path.read_text(encoding="utf-8"))
    assert data["server"] == {"host": "127.0.0.1", "port": 18080}
    assert data["udp"] == {
        "data_host": "127.0.0.1",
        "data_port": 19080,
        "control_host": "127.0.0.1",
        "control_port": 19180,
    }
    assert data["gps"]["gps_enabled"] is False
    assert data["storage"]["history_db_path"].endswith("history.db")
    assert data["storage"]["app_log_path"].endswith("app.log")


def test_build_isolated_server_env_sets_runtime_paths(tmp_path: Path) -> None:
    env = build_isolated_server_env(
        tmp_path,
        repo_root=SERVER_ROOT.parent.parent,
        extra_env={"VIBESENSOR_SERVE_STATIC": "0", "CUSTOM_FLAG": "1"},
    )

    assert env["PYTHONUNBUFFERED"] == "1"
    assert env["VIBESENSOR_UPDATE_STATE_PATH"].endswith("data/update_status.json")
    assert env["VIBESENSOR_FIRMWARE_CACHE_DIR"].endswith("firmware")
    assert env["VIBESENSOR_REPO_PATH"] == str(SERVER_ROOT.parent.parent)
    assert env["VIBESENSOR_SERVE_STATIC"] == "0"
    assert env["CUSTOM_FLAG"] == "1"


def test_isolated_server_without_a_repo_never_sees_the_device_venv(tmp_path: Path) -> None:
    env = build_isolated_server_env(tmp_path)

    assert env["VIBESENSOR_REPO_PATH"] == str(tmp_path)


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
    isolated = build_isolated_server_config(
        device_config,
        tmp_path / "runtime",
        host="127.0.0.1",
        port=18080,
        udp_data_port=19080,
        udp_control_port=19180,
    )

    result = subprocess.run(
        build_server_subprocess_cmd(isolated.config_path, device_config=device_config),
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


def test_a_missing_seed_data_dir_is_refused(tmp_path: Path) -> None:
    device_config = tmp_path / "device.yaml"
    device_config.write_text("server: {}\n", encoding="utf-8")

    with pytest.raises(FileNotFoundError, match="Seed data dir does not exist"):
        build_isolated_server_config(
            device_config,
            tmp_path / "runtime",
            host="127.0.0.1",
            port=18080,
            udp_data_port=19080,
            udp_control_port=19180,
            data_seed_dir=tmp_path / "missing",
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
        terminate_subprocess(process, timeout_s=0.5, kill_timeout_s=5.0)

    assert process.returncode == -signal.SIGKILL
    assert time.monotonic() - started < 5.0
    assert _gone(child_pid), "the server's child outlived it"
    # Terminating a server that has already exited is a no-op.
    terminate_subprocess(process)
