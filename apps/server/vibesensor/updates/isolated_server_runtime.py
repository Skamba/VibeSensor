"""Run a server on its own ports and data directory, beside the real one.

The release smoke test starts one before an update switches to the release,
and the e2e tests start one per worker.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import IO

import yaml

__all__ = [
    "build_isolated_server_config",
    "build_isolated_server_env",
    "build_server_subprocess_cmd",
    "start_server_subprocess",
    "terminate_subprocess",
]


_SERVER_SUBPROCESS_BOOTSTRAP = "\n".join(
    [
        "from vibesensor.app.serve import APP_FACTORY_TARGET, run_server",
        "from vibesensor.app.config_loader import load_config",
        "from vibesensor.common.process_settings import export_config_path_env",
        "import sys",
        "from pathlib import Path",
        "config_path = Path(sys.argv[1])",
        # The device's own config, which the isolated one was built from: a config
        # this release rejects fails here and not only after the switch.
        "for device_config in sys.argv[2:]:",
        "    load_config(Path(device_config))",
        "config = load_config(config_path)",
        "export_config_path_env(config_path)",
        "run_server(",
        "    APP_FACTORY_TARGET,",
        "    host=config.server.host,",
        "    port=config.server.port,",
        "    factory=True,",
        ")",
    ],
)


def _load_yaml_mapping(path: Path) -> dict[str, object]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected config mapping in {path}")
    return data


def _mapping_section(root: dict[str, object], key: str) -> dict[str, object]:
    value = root.get(key)
    if value is None:
        section: dict[str, object] = {}
        root[key] = section
        return section
    if not isinstance(value, dict):
        raise ValueError(f"Expected config section {key!r} to be a mapping")
    return value


def build_isolated_server_config(
    source_config: Path,
    runtime_root: Path,
    *,
    host: str,
    port: int,
    udp_data_port: int,
    udp_control_port: int,
) -> Path:
    """Write *source_config* for a server on these ports whose files are in *runtime_root*."""
    if udp_data_port > 65535 or udp_control_port > 65535:
        raise ValueError(
            f"UDP ports exceed range: data_port={udp_data_port} control_port={udp_control_port}",
        )

    data = _load_yaml_mapping(source_config)
    runtime_root.mkdir(parents=True, exist_ok=True)

    runtime_data = runtime_root / "data"
    runtime_data.mkdir(exist_ok=True)

    server = _mapping_section(data, "server")
    server["host"] = host
    server["port"] = port

    udp = _mapping_section(data, "udp")
    udp["data_host"] = host
    udp["data_port"] = udp_data_port
    udp["control_host"] = host
    udp["control_port"] = udp_control_port

    gps = _mapping_section(data, "gps")
    gps["gps_enabled"] = False

    storage = _mapping_section(data, "storage")
    storage["history_db_path"] = str(runtime_data / "history.db")
    storage["app_log_path"] = str(runtime_data / "app.log")

    config_path = runtime_root / "runtime.yaml"
    config_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return config_path


def build_isolated_server_env(runtime_root: Path) -> dict[str, str]:
    data_dir = runtime_root / "data"
    firmware_dir = runtime_root / "firmware"
    data_dir.mkdir(parents=True, exist_ok=True)
    firmware_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["VIBESENSOR_UPDATE_STATE_PATH"] = str(data_dir / "update_status.json")
    env["VIBESENSOR_FIRMWARE_CACHE_DIR"] = str(firmware_dir)
    # The updater points at the empty runtime root, so the isolated server can
    # never see or touch the device's real venv slots.
    env["VIBESENSOR_REPO_PATH"] = str(runtime_root)
    return env


def build_server_subprocess_cmd(
    config_path: Path,
    *,
    device_config: Path | None = None,
) -> list[str]:
    """Command that serves *config_path*, after loading *device_config* as a check."""
    cmd = [sys.executable, "-c", _SERVER_SUBPROCESS_BOOTSTRAP, str(config_path)]
    if device_config is not None:
        cmd.append(str(device_config))
    return cmd


def start_server_subprocess(
    config_path: Path,
    *,
    env: Mapping[str, str],
    stdout: IO[str],
    device_config: Path,
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        build_server_subprocess_cmd(config_path, device_config=device_config),
        stdout=stdout,
        stderr=subprocess.STDOUT,
        text=True,
        env=dict(env),
        start_new_session=True,
    )


def terminate_subprocess(process: subprocess.Popen[str], *, timeout_s: float = 10.0) -> None:
    """Stop *process* and its children: it leads its own session, so its group is all of them."""
    if process.poll() is not None:
        return
    # Its exit in this instant leaves no group to signal.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5.0)
