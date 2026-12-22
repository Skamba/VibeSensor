from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path

from vibesensor.recording.run_schema import GuidedPhaseName
from vibesensor.simulator.wheel_kinematics import SimCar, SimTire
from vibesensor.updates.http_client import read_json_response, read_text_response

LOCAL_SERVER_HOSTS = {"127.0.0.1", "localhost", "0.0.0.0"}


def _normalize_http_host(host: str) -> str:
    return "127.0.0.1" if host == "0.0.0.0" else host


def server_health_url(host: str, port: int) -> str:
    return f"http://{_normalize_http_host(host)}:{port}/api/sensors"


def _speed_source_url(host: str, port: int) -> str:
    return f"http://{_normalize_http_host(host)}:{port}/api/settings/speed-source"


def check_server_running(host: str, port: int, timeout_s: float = 1.0) -> bool:
    url = server_health_url(host, port)
    try:
        status, _body = read_text_response(
            url,
            timeout_s=timeout_s,
            context="simulator health check",
        )
        return status == 200
    except OSError:
        return False


def _analysis_settings_url(host: str, port: int) -> str:
    return f"http://{_normalize_http_host(host)}:{port}/api/settings/analysis"


def _positive(payload: Mapping[str, object], key: str) -> float | None:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return float(value)


def _axle_tire(payload: Mapping[str, object], axle: str, default: SimTire) -> SimTire:
    width = _positive(payload, f"{axle}_tire_width_mm")
    aspect = _positive(payload, f"{axle}_tire_aspect_pct")
    rim = _positive(payload, f"{axle}_rim_in")
    if width is None or aspect is None or rim is None:
        return default
    return SimTire(width, aspect, rim)


def fetch_active_car(host: str, port: int, timeout_s: float) -> SimCar | None:
    """The server's active car as the simulator drives it: its tire sizes and ratios.

    Only the car's specifications are read; how its wheels turn is the
    simulator's own wheel kinematics. ``None`` unless the car has a tire size,
    final drive and gear.
    """
    parsed: object = read_json_response(
        _analysis_settings_url(host, port),
        timeout_s=timeout_s,
        context="simulator active-car settings",
    )
    if not isinstance(parsed, dict):
        return None
    width = _positive(parsed, "tire_width_mm")
    aspect = _positive(parsed, "tire_aspect_pct")
    rim = _positive(parsed, "rim_in")
    final_drive = _positive(parsed, "final_drive_ratio")
    gear = _positive(parsed, "current_gear_ratio")
    if width is None or aspect is None or rim is None or final_drive is None or gear is None:
        return None
    tire = SimTire(width, aspect, rim)
    front = _axle_tire(parsed, "front", tire)
    rear = _axle_tire(parsed, "rear", tire)
    return SimCar(
        tires=(front, front, rear, rear),
        final_drive_ratio=final_drive,
        top_gear_ratio=gear,
    )


def set_server_speed_override_kmh(
    host: str, port: int, speed_kmh: float, timeout_s: float
) -> float | None:
    payload = json.dumps({"speed_source": "manual", "manual_speed_kph": float(speed_kmh)}).encode(
        "utf-8"
    )
    parsed: object = read_json_response(
        _speed_source_url(host, port),
        method="PUT",
        headers={"Content-Type": "application/json"},
        content=payload,
        timeout_s=timeout_s,
        context="simulator speed override",
    )
    value = parsed.get("manual_speed_kph") if isinstance(parsed, dict) else None
    return float(value) if isinstance(value, (int, float)) else None


def select_server_gps_speed(host: str, port: int, timeout_s: float) -> None:
    """Switch the server to GPS speed, which the simulated GPS receiver reports."""
    read_json_response(
        _speed_source_url(host, port),
        method="PUT",
        headers={"Content-Type": "application/json"},
        content=json.dumps({"speed_source": "gps"}).encode("utf-8"),
        timeout_s=timeout_s,
        context="simulator GPS speed source",
    )


def wait_for_server_gps_speed(host: str, port: int, timeout_s: float) -> None:
    """Block until the server reads a fresh GPS speed (it retries a refused gpsd every 2 s)."""
    url = f"{_speed_source_url(host, port)}/status"
    deadline = time.monotonic() + timeout_s
    while True:
        status: object = read_json_response(
            url, timeout_s=2.0, context="simulator GPS speed status"
        )
        age_s = status.get("last_update_age_s") if isinstance(status, dict) else None
        if (
            isinstance(status, dict)
            and status.get("speed_source") == "gps"
            and status.get("raw_speed_kmh") is not None
            and isinstance(age_s, (int, float))
            and age_s < 1.0
        ):
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(f"server read no GPS speed from the simulator: {status}")
        time.sleep(0.2)


def mark_server_guided_phase(
    host: str, port: int, phase: GuidedPhaseName | None, timeout_s: float
) -> None:
    """Mark the guided test-drive step, as the driver does from the Live page."""
    read_json_response(
        f"http://{_normalize_http_host(host)}:{port}/api/recording/guided-phase",
        method="POST",
        headers={"Content-Type": "application/json"},
        content=json.dumps({"phase": phase}).encode("utf-8"),
        timeout_s=timeout_s,
        context="simulator guided phase",
    )


def local_server_command(config_path: Path) -> list[str]:
    """Command that serves *config_path* as ``vibesensor-server`` does.

    It calls that entry point: the ``vibesensor.app`` package has no
    ``__main__`` module, so ``python -m`` cannot run it.
    """
    return [
        sys.executable,
        "-c",
        "from vibesensor.cli.server import main; main()",
        "--config",
        str(config_path),
    ]


def _start_local_server(config_path: Path, repo_root: Path) -> subprocess.Popen[str]:
    cmd = local_server_command(config_path)
    return subprocess.Popen(cmd, cwd=str(repo_root / "apps" / "server"), text=True)


def maybe_start_server(args: argparse.Namespace, repo_root: Path) -> subprocess.Popen[str] | None:
    host = args.server_host.strip().lower()
    if host not in LOCAL_SERVER_HOSTS:
        print(
            f"Auto-start skipped: server host {args.server_host!r} is not local. "
            "Start the server manually on that host."
        )
        return None

    srv_host = args.server_host
    srv_port = args.server_http_port
    check_timeout = args.server_check_timeout
    health_url = server_health_url(srv_host, srv_port)

    for _ in range(5):
        if check_server_running(srv_host, srv_port, timeout_s=check_timeout):
            print(f"Server already running at {health_url}")
            return None
        time.sleep(0.2)

    if check_server_running(srv_host, srv_port, timeout_s=check_timeout):
        print(f"Server already running at {health_url}")
        return None

    config_path = Path(args.server_config)
    if not config_path.is_absolute():
        config_path = repo_root / config_path
    print(f"Server not reachable. Starting local app with config: {config_path}")
    proc = _start_local_server(config_path, repo_root)
    deadline = time.monotonic() + args.server_start_timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            if check_server_running(srv_host, srv_port, timeout_s=check_timeout):
                print(f"Detected existing healthy server after auto-start race at {health_url}")
                return None
            raise RuntimeError(f"Auto-started server exited early with code {proc.returncode}")
        if check_server_running(srv_host, srv_port, timeout_s=check_timeout):
            print(f"Server is now reachable at {health_url}")
            return proc
        time.sleep(0.3)
    proc.terminate()
    raise RuntimeError("Auto-started server did not become ready before timeout")
