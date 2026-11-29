from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from pypdf import PdfReader

from vibesensor.dsp.constants import FFT_N, SAMPLE_RATE_HZ
from vibesensor.simulator.sim_client import make_client_id

ROOT = Path(__file__).resolve().parents[3]

ANALYSIS_WINDOW_S = FFT_N / SAMPLE_RATE_HZ
"""One server FFT analysis window (2048 samples at 800 Hz = 2.56 s)."""

ANALYZABLE_SIM_DURATION_S = 2 * ANALYSIS_WINDOW_S
"""Shortest simulator run that reliably yields a run post-analysis can complete.

Strength metrics only exist once a sensor has streamed a full analysis window; a
shorter capture ends in ``MissingStrengthMetricsError``. The second window covers
simulator startup and client registration.
"""

CAPPED_RECORDING_S = 10.0
"""Recording cap of the ``capped_e2e_server``: two analysis windows plus margin."""


@dataclass(frozen=True)
class ApiResponse:
    status: int
    body: bytes
    headers: dict[str, str]


def api_request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    expected_status: int | tuple[int, ...] = 200,
    timeout: int = 30,
) -> ApiResponse:
    expected_statuses = (
        (expected_status,) if isinstance(expected_status, int) else tuple(expected_status)
    )
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = Request(f"{base_url}{path}", data=payload, method=method, headers=headers)
    try:
        with urlopen(req, timeout=timeout) as resp:
            if resp.status not in expected_statuses:
                raise AssertionError(
                    f"{method} {path} returned {resp.status}, expected {expected_statuses}"
                )
            return ApiResponse(
                status=resp.status,
                body=resp.read(),
                headers={k.lower(): v for k, v in resp.headers.items()},
            )
    except HTTPError as exc:
        if exc.code not in expected_statuses:
            raise
        return ApiResponse(
            status=exc.code,
            body=exc.read(),
            headers={k.lower(): v for k, v in exc.headers.items()},
        )


def api_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    expected_status: int | tuple[int, ...] = 200,
    timeout: int = 30,
) -> dict:
    resp = api_request(
        base_url,
        path,
        method=method,
        body=body,
        expected_status=expected_status,
        timeout=timeout,
    )
    return json.loads(resp.body) if resp.body else {}


def api_bytes(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    expected_status: int | tuple[int, ...] = 200,
    timeout: int = 30,
) -> ApiResponse:
    return api_request(
        base_url,
        path,
        method=method,
        body=body,
        expected_status=expected_status,
        timeout=timeout,
    )


def recording_status(base_url: str) -> dict:
    return api_json(base_url, "/api/recording/status")


def pdf_text(pdf_bytes: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join(filter(None, (page.extract_text() for page in reader.pages))).lower()


def normalize_location(text: str) -> str:
    """Lowercase and collapse whitespace/hyphens/underscores to a single space."""
    return re.sub(r"[\s\-_]+", " ", str(text).strip().lower())


def non_ref_findings(data: dict) -> list[dict]:
    """Return non-reference findings from a payload containing a findings list."""
    return [
        finding
        for finding in data.get("findings", [])
        if isinstance(finding, dict) and not str(finding.get("finding_id", "")).startswith("REF_")
    ]


def simulator_command(
    *,
    base_url: str,
    sim_host: str,
    sim_data_port: str,
    sim_control_port: str,
    gps_port: str | None,
    duration_s: float,
    count: int = 4,
    names: str = "front-left,front-right,rear-left,rear-right",
    scenario: str = "one-wheel-mild",
    fault_wheel: str = "rear-left",
    speed_kmh: float = 0.0,
) -> list[str]:
    return [
        sys.executable,
        "-m",
        "vibesensor.simulator.sim_sender",
        "--server-host",
        sim_host,
        "--server-data-port",
        sim_data_port,
        "--server-control-port",
        sim_control_port,
        "--server-http-port",
        base_url.rsplit(":", 1)[-1],
        "--count",
        str(count),
        "--names",
        names,
        "--scenario",
        scenario,
        "--fault-wheel",
        fault_wheel,
        "--speed-kmh",
        str(speed_kmh),
        "--duration",
        str(duration_s),
        "--no-auto-server",
        "--no-interactive",
        *(["--gps-port", gps_port] if gps_port is not None else []),
    ]


def run_simulator(**kwargs: Any) -> None:
    """Run ``vibesensor-sim`` to completion; ``kwargs`` are ``simulator_command``'s."""
    subprocess.run(simulator_command(**kwargs), cwd=str(ROOT), check=True)


def sim_client_ids(count: int) -> list[str]:
    """API ids of the sensors a ``run_simulator(count=count)`` run registers.

    The simulator derives each sensor id from its index, so every run with the
    same count registers the same ids.
    """
    return [make_client_id(index + 1).hex() for index in range(count)]


def registered_client_ids(base_url: str) -> set[str]:
    return {str(client["id"]) for client in api_json(base_url, "/api/clients")["clients"]}


def remove_all_clients(base_url: str) -> None:
    """Remove every registered client; the server releases their assigned locations.

    A test that assigns locations must call this before its clients age out of the
    registry, or later tests on the same server get 409 conflicts for those locations.
    """
    for client_id in registered_client_ids(base_url):
        api_json(base_url, f"/api/clients/{client_id}", method="DELETE", expected_status=(200, 404))


def wait_for(
    predicate,
    *,
    timeout_s: float,
    interval_s: float = 0.5,
    message: str,
    state: Callable[[], object] | None = None,
):
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        if state is not None:
            last = state()
        time.sleep(interval_s)
    raise AssertionError(f"{message}; last={last!r}")


def wait_for_stable(
    predicate,
    *,
    timeout_s: float,
    stable_for_s: float,
    interval_s: float = 0.5,
    message: str,
    state: Callable[[], object] | None = None,
):
    deadline = time.monotonic() + timeout_s
    stable_since: float | None = None
    last = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            now = time.monotonic()
            if stable_since is None:
                stable_since = now
            elif (now - stable_since) >= stable_for_s:
                return last
        else:
            stable_since = None
        if state is not None:
            last = state()
        time.sleep(interval_s)
    raise AssertionError(f"{message}; last={last!r}")


def wait_run_status(
    base_url: str,
    run_id: str,
    *,
    statuses: tuple[str, ...] = ("complete",),
    timeout_s: float = 90.0,
) -> dict:
    def _check() -> dict | None:
        run = api_json(base_url, f"/api/history/{run_id}")
        status = str(run.get("status") or "")
        return run if status in statuses else None

    return wait_for(
        _check,
        timeout_s=timeout_s,
        interval_s=0.5,
        message=f"Run {run_id} did not reach statuses {statuses}",
        state=lambda: api_json(base_url, f"/api/history/{run_id}", expected_status=(200, 404)),
    )


def history_run_ids(base_url: str) -> set[str]:
    return {str(item["run_id"]) for item in api_json(base_url, "/api/history").get("runs", [])}


def _artifact_wait_state(
    base_url: str,
    run_id: str,
    *,
    last_response: ApiResponse | None,
) -> dict[str, object]:
    run = api_json(base_url, f"/api/history/{run_id}", expected_status=(200, 404))
    state = {
        "run_id": run_id,
        "history_status": run.get("status"),
        "error_message": run.get("error_message"),
        "sample_count": run.get("sample_count"),
    }
    if last_response is not None:
        state["artifact_status"] = last_response.status
        state["artifact_body_preview"] = last_response.body[:160].decode(
            "utf-8",
            errors="replace",
        )
    return state


def wait_export_ready(base_url: str, run_id: str, *, timeout_s: float = 30.0) -> ApiResponse:
    last_response: ApiResponse | None = None

    def _check() -> ApiResponse | None:
        nonlocal last_response
        last_response = api_bytes(
            base_url,
            f"/api/history/{run_id}/export",
            expected_status=(200, 404, 422),
        )
        return last_response if last_response.status == 200 else None

    return wait_for(
        _check,
        timeout_s=timeout_s,
        interval_s=0.5,
        message=f"Export for run {run_id} did not become available",
        state=lambda: _artifact_wait_state(
            base_url,
            run_id,
            last_response=last_response,
        ),
    )


def wait_report_pdf_ready(
    base_url: str,
    run_id: str,
    *,
    lang: str | None = None,
    timeout_s: float = 30.0,
) -> ApiResponse:
    path = f"/api/history/{run_id}/report.pdf"
    if lang:
        path = f"{path}?lang={lang}"
    last_response: ApiResponse | None = None

    def _check() -> ApiResponse | None:
        nonlocal last_response
        last_response = api_bytes(
            base_url,
            path,
            expected_status=(200, 404, 422),
        )
        return last_response if last_response.status == 200 else None

    return wait_for(
        _check,
        timeout_s=timeout_s,
        interval_s=0.5,
        message=f"Report PDF for run {run_id} did not become available",
        state=lambda: _artifact_wait_state(
            base_url,
            run_id,
            last_response=last_response,
        ),
    )


def parse_export_zip(raw: bytes) -> tuple[dict, list[dict[str, str]], set[str]]:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as archive:
        names = set(archive.namelist())
        json_name = next(name for name in names if "/" not in name and name.endswith(".json"))
        csv_name = next(name for name in names if name.endswith("_analysis_windows.csv"))
        run_json = json.loads(archive.read(json_name).decode("utf-8"))
        rows = list(csv.DictReader(io.StringIO(archive.read(csv_name).decode("utf-8"))))
    return run_json, rows, names


def assert_export_entries(names: set[str], run_id: str) -> None:
    """Top level holds the run JSON + analysis-window CSV; raw capture sits under raw-capture/."""
    assert {name for name in names if "/" not in name} == {
        f"{run_id}.json",
        f"{run_id}_analysis_windows.csv",
    }
    raw_names = {name for name in names if name.startswith("raw-capture/")}
    assert "raw-capture/manifest.json" in raw_names
    assert any(name.endswith(".raw.i16le") for name in raw_names)
    assert any(name.endswith(".index.jsonl") for name in raw_names)
    assert names == raw_names | {f"{run_id}.json", f"{run_id}_analysis_windows.csv"}


def run_cleanup_steps(*steps: tuple[str, Callable[[], object]]) -> None:
    errors: list[Exception] = []
    for label, step in steps:
        try:
            step()
        except Exception as exc:
            exc.add_note(f"cleanup step failed: {label}")
            errors.append(exc)
    if errors:
        raise ExceptionGroup("one or more E2E cleanup steps failed", errors)
