"""The simulated drive's side of the server's HTTP API, and its auto-start."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from vibesensor.recording.run_schema import GuidedPhaseName
from vibesensor.simulator.wheel_kinematics import SimCar, SimTire
from vibesensor.updates.http_client import read_json_response, read_text_response

__all__ = ["SimServer", "local_server_command", "maybe_start_server"]

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "0.0.0.0"}


@dataclass(frozen=True, slots=True)
class SimServer:
    """The server the simulated sensors report to.

    Its methods block, and raise ``OSError`` when the server does not answer
    and ``ValueError`` when the answer is no JSON.
    """

    host: str
    http_port: int
    timeout_s: float

    def url(self, path: str) -> str:
        host = "127.0.0.1" if self.host == "0.0.0.0" else self.host
        return f"http://{host}:{self.http_port}{path}"

    def _get(self, path: str) -> Mapping[str, object]:
        answer: object = read_json_response(
            self.url(path), timeout_s=self.timeout_s, context=f"simulator {path}"
        )
        return answer if isinstance(answer, dict) else {}

    def _send(self, method: str, path: str, body: Mapping[str, object]) -> Mapping[str, object]:
        answer: object = read_json_response(
            self.url(path),
            method=method,
            headers={"Content-Type": "application/json"},
            content=json.dumps(body).encode("utf-8"),
            timeout_s=self.timeout_s,
            context=f"simulator {path}",
        )
        return answer if isinstance(answer, dict) else {}

    def is_running(self) -> bool:
        try:
            status, _body = read_text_response(
                self.url("/api/sensors"),
                timeout_s=self.timeout_s,
                context="simulator health check",
            )
        except OSError:
            return False
        return status == 200

    def active_car(self) -> SimCar | None:
        """The server's active car as the simulator drives it: its tire sizes and ratios.

        Only the car's specifications are read; how its wheels turn is the
        simulator's own wheel kinematics. ``None`` unless the car has a tire
        size, final drive and gear.
        """
        settings = self._get("/api/settings/analysis")
        tire = _tire(settings, "tire_width_mm", "tire_aspect_pct", "rim_in")
        final_drive = _positive(settings, "final_drive_ratio")
        gear = _positive(settings, "current_gear_ratio")
        if tire is None or final_drive is None or gear is None:
            return None
        front, rear = (
            _tire(settings, f"{axle}_tire_width_mm", f"{axle}_tire_aspect_pct", f"{axle}_rim_in")
            or tire
            for axle in ("front", "rear")
        )
        return SimCar(
            tires=(front, front, rear, rear), final_drive_ratio=final_drive, top_gear_ratio=gear
        )

    def type_in_speed(self, speed_kmh: float) -> float | None:
        """Set the manual speed, as the driver does; returns the speed the server took."""
        answer = self._send(
            "PUT",
            "/api/settings/speed-source",
            {"speed_source": "manual", "manual_speed_kph": float(speed_kmh)},
        )
        value = answer.get("manual_speed_kph")
        return float(value) if isinstance(value, (int, float)) else None

    def select_gps_speed(self) -> None:
        """Switch the server to GPS speed, which the simulated GPS receiver reports."""
        self._send("PUT", "/api/settings/speed-source", {"speed_source": "gps"})

    def wait_for_gps_speed(self, timeout_s: float) -> None:
        """Block until the server reads a fresh GPS speed (it retries a refused gpsd every 2 s)."""
        deadline = time.monotonic() + timeout_s
        while True:
            status = self._get("/api/settings/speed-source/status")
            age_s = status.get("last_update_age_s")
            if (
                status.get("speed_source") == "gps"
                and status.get("raw_speed_kmh") is not None
                and isinstance(age_s, (int, float))
                and age_s < 1.0
            ):
                return
            if time.monotonic() >= deadline:
                raise RuntimeError(f"server read no GPS speed from the simulator: {status}")
            time.sleep(0.2)

    def mark_guided_phase(self, phase: GuidedPhaseName | None) -> None:
        """Mark the guided test-drive step, as the driver does from the Live page."""
        self._send("POST", "/api/recording/guided-phase", {"phase": phase})


def _positive(payload: Mapping[str, object], key: str) -> float | None:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return float(value)


def _tire(payload: Mapping[str, object], *keys: str) -> SimTire | None:
    width, aspect, rim = (_positive(payload, key) for key in keys)
    if width is None or aspect is None or rim is None:
        return None
    return SimTire(width, aspect, rim)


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


def maybe_start_server(
    server: SimServer, *, config_path: Path, start_timeout_s: float, repo_root: Path
) -> subprocess.Popen[str] | None:
    """Start a server on this machine unless one answers; the caller stops the returned process."""
    if server.host.strip().lower() not in _LOCAL_HOSTS:
        print(
            f"Auto-start skipped: server host {server.host!r} is not local. "
            "Start the server manually on that host."
        )
        return None
    health_url = server.url("/api/sensors")
    for attempt in range(6):
        if attempt:
            time.sleep(0.2)
        if server.is_running():
            print(f"Server already running at {health_url}")
            return None

    config_path = repo_root / config_path
    print(f"Server not reachable. Starting local app with config: {config_path}")
    process = subprocess.Popen(
        local_server_command(config_path), cwd=str(repo_root / "apps" / "server"), text=True
    )
    deadline = time.monotonic() + start_timeout_s
    while time.monotonic() < deadline:
        exited = process.poll() is not None
        if server.is_running():
            if exited:
                print(f"Detected existing healthy server after auto-start race at {health_url}")
                return None
            print(f"Server is now reachable at {health_url}")
            return process
        if exited:
            raise RuntimeError(f"Auto-started server exited early with code {process.returncode}")
        time.sleep(0.3)
    process.terminate()
    raise RuntimeError("Auto-started server did not become ready before timeout")
