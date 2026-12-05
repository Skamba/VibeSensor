"""Boot check: a switched-to slot is confirmed when healthy and reverted otherwise."""

from __future__ import annotations

import json
import signal
import socket
import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from test_support.venv_slots import add_slot, make_legacy_venv

from vibesensor.updates.boot_check import (
    HEALTH_DEADLINE_S,
    MAX_CANDIDATE_STARTS,
    PENDING_FILE,
    REVERTED_FILE,
    SERVER_APP,
    PendingBoot,
    is_healthy,
    not_working_reason,
    prepare_boot,
    read_pending,
    supervise,
)
from vibesensor.updates.venv_slots import VenvSlots

_HEALTH_URL = "http://127.0.0.1:9/api/health"


def _slots_with_candidate(tmp_path: Path, *, app_script: str | None = None) -> VenvSlots:
    """Slot 1.0 (adopted) and candidate 2.0, switched to 2.0 with a pending boot check."""
    root = make_legacy_venv(tmp_path / ".venv", server_script=app_script)
    slots = VenvSlots(root)
    slots.adopt("1.0")
    add_slot(slots, "2.0")
    if app_script is not None:
        for name, label in (("1.0", "previous"), ("2.0", "candidate")):
            app = slots.slot_dir(name) / "bin" / SERVER_APP
            app.write_text(app_script.replace("LABEL", label), encoding="utf-8")
    slots.activate("2.0", health_url=_HEALTH_URL)
    return slots


def _write_pending(slots: VenvSlots, **changes: object) -> None:
    data = json.loads((slots.root / PENDING_FILE).read_text())
    data.update(changes)
    (slots.root / PENDING_FILE).write_text(json.dumps(data))


def test_no_pending_marker_runs_the_slot_unchecked(tmp_path: Path) -> None:
    slots = _slots_with_candidate(tmp_path)
    (slots.root / PENDING_FILE).unlink()

    assert prepare_boot(slots.root, "2.0") == ("2.0", None)


def test_first_candidate_start_is_counted_and_supervised(tmp_path: Path) -> None:
    slots = _slots_with_candidate(tmp_path)

    run_slot, pending = prepare_boot(slots.root, "2.0")

    assert run_slot == "2.0"
    assert pending is not None and pending.starts == 1
    assert read_pending(slots.root) == pending


def test_stale_marker_for_a_slot_that_never_became_active_is_dropped(tmp_path: Path) -> None:
    slots = _slots_with_candidate(tmp_path)

    assert prepare_boot(slots.root, "1.0") == ("1.0", None)
    assert not (slots.root / PENDING_FILE).exists()


def test_candidate_that_keeps_exiting_is_reverted_before_systemds_start_limit(
    tmp_path: Path,
) -> None:
    slots = _slots_with_candidate(tmp_path)
    _write_pending(slots, starts=MAX_CANDIDATE_STARTS)

    assert prepare_boot(slots.root, "2.0") == ("1.0", None)
    assert slots.active_slot() == "1.0"
    assert not (slots.root / PENDING_FILE).exists()
    reverted = json.loads((slots.root / REVERTED_FILE).read_text())
    assert reverted["candidate"] == "2.0"
    assert reverted["previous"] == "1.0"
    assert reverted["reason"] == "server exited 2 times before becoming healthy"


def test_missing_previous_slot_keeps_the_candidate_without_a_check(tmp_path: Path) -> None:
    slots = _slots_with_candidate(tmp_path)
    slots.remove_slot("1.0")

    assert prepare_boot(slots.root, "2.0") == ("2.0", None)
    assert slots.active_slot() == "2.0"


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"starts": "1"}, id="starts-text"),
        pytest.param({"starts": True}, id="starts-bool"),
        pytest.param({"deadline_s": "150"}, id="deadline-text"),
        pytest.param({"health_url": None}, id="health-url-null"),
        pytest.param({"candidate": 2}, id="candidate-number"),
        pytest.param({"previous": None}, id="previous-null"),
        pytest.param({"db_corrupt_before": "yes"}, id="db-corrupt-before-text"),
    ],
)
def test_a_marker_with_a_wrongly_typed_field_never_stops_the_server_starting(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    """A wrong type passed for a pending boot and crashed every start of the launcher."""
    slots = _slots_with_candidate(tmp_path)
    _write_pending(slots, **changes)

    assert read_pending(slots.root) is None
    assert prepare_boot(slots.root, "2.0") == ("2.0", None)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _pending() -> PendingBoot:
    return PendingBoot(candidate="2.0", previous="1.0", health_url=_HEALTH_URL, starts=1)


def test_supervisor_confirms_a_healthy_candidate(tmp_path: Path) -> None:
    slots = _slots_with_candidate(tmp_path)
    clock = _Clock()
    answers = iter([False, False, True])

    outcome = supervise(
        slots.root,
        _pending(),
        4242,
        probe=lambda _url: next(answers),
        sleep=clock.sleep,
        clock=clock,
        kill=lambda _pid, _sig: None,
    )

    assert outcome == "confirmed"
    assert not (slots.root / PENDING_FILE).exists()
    assert slots.active_slot() == "2.0"


def test_supervisor_reverts_and_kills_a_candidate_that_never_gets_healthy(
    tmp_path: Path,
) -> None:
    slots = _slots_with_candidate(tmp_path)
    clock = _Clock()
    signals: list[tuple[int, int]] = []

    outcome = supervise(
        slots.root,
        _pending(),
        4242,
        probe=lambda _url: False,
        sleep=clock.sleep,
        clock=clock,
        kill=lambda pid, sig: signals.append((pid, sig)),
    )

    assert outcome == "reverted"
    assert clock.now >= HEALTH_DEADLINE_S
    assert signals[-1] == (4242, signal.SIGKILL)
    assert slots.active_slot() == "1.0"
    assert f"not healthy within {HEALTH_DEADLINE_S:g} s" in (slots.root / REVERTED_FILE).read_text()


def test_supervisor_leaves_the_decision_to_the_next_start_when_the_server_dies(
    tmp_path: Path,
) -> None:
    slots = _slots_with_candidate(tmp_path)

    def _gone(_pid: int, _sig: int) -> None:
        raise ProcessLookupError

    outcome = supervise(
        slots.root, _pending(), 4242, probe=lambda _url: False, sleep=lambda _s: None, kill=_gone
    )

    assert outcome == "server-exited"
    assert slots.active_slot() == "2.0"
    assert (slots.root / PENDING_FILE).exists()


@pytest.fixture
def health_server() -> Iterator[tuple[str, dict[str, object]]]:
    payload: dict[str, object] = {}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/api/health", payload
    finally:
        server.shutdown()
        server.server_close()


def _ready_payload(**changes: object) -> dict[str, object]:
    """The /api/health fields the boot check reads, for a server that works."""
    payload: dict[str, object] = {
        "status": "ok",
        "startup_state": "ready",
        "startup_error": None,
        "background_task_failures": {},
        "db_corruption_detected": False,
        "processing_state": "ok",
        "degradation_reasons": [],
    }
    payload.update(changes)
    return payload


def _supervise_against(slots: VenvSlots, url: str, *, db_corrupt_before: bool = False) -> str:
    """Supervise with the real health probe, as the launcher's supervisor does."""
    clock = _Clock()
    pending = PendingBoot(
        candidate="2.0",
        previous="1.0",
        health_url=url,
        starts=1,
        db_corrupt_before=db_corrupt_before,
    )
    return supervise(
        slots.root,
        pending,
        4242,
        sleep=clock.sleep,
        clock=clock,
        kill=lambda _pid, _sig: None,
    )


def test_update_that_works_is_confirmed_despite_sensor_warnings(
    tmp_path: Path, health_server: tuple[str, dict[str, object]]
) -> None:
    """Sensor and device warnings are not the new version's fault; reverting fixes none."""
    url, served = health_server
    served.update(
        _ready_payload(
            status="warn",
            degradation_reasons=["frames_dropped", "sensor_timestamp_lag"],
            subsystems={
                "ingest": {"status": "degraded", "reason_codes": ["frames_dropped"]},
                "root_side": {"status": "degraded", "reason_codes": ["root_side_outdated"]},
            },
            root_side={"state": "outdated"},
        )
    )
    slots = _slots_with_candidate(tmp_path)

    assert _supervise_against(slots, url) == "confirmed"
    assert slots.active_slot() == "2.0"


def test_update_whose_startup_failed_is_reverted(
    tmp_path: Path, health_server: tuple[str, dict[str, object]]
) -> None:
    url, served = health_server
    served.update(
        _ready_payload(
            status="degraded",
            startup_state="failed",
            startup_error="RuntimeError: history schema migration failed",
            degradation_reasons=["startup_state:failed", "startup_error"],
        )
    )
    slots = _slots_with_candidate(tmp_path)

    assert _supervise_against(slots, url) == "reverted"
    assert slots.active_slot() == "1.0"


@pytest.mark.parametrize(
    ("db_corrupt_before", "outcome", "active"),
    [
        pytest.param(False, "reverted", "1.0", id="corruption-came-with-the-update"),
        pytest.param(True, "confirmed", "2.0", id="already-corrupt-before-the-update"),
    ],
)
def test_a_corrupt_history_db_reverts_only_an_update_it_came_with(
    tmp_path: Path,
    health_server: tuple[str, dict[str, object]],
    db_corrupt_before: bool,
    outcome: str,
    active: str,
) -> None:
    """The previous version opens the same corrupt file: going back repairs nothing."""
    url, served = health_server
    served.update(
        _ready_payload(
            status="degraded",
            db_corruption_detected=True,
            degradation_reasons=["db_corruption_detected"],
        )
    )
    slots = _slots_with_candidate(tmp_path)

    assert _supervise_against(slots, url, db_corrupt_before=db_corrupt_before) == outcome
    assert slots.active_slot() == active


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        pytest.param(_ready_payload(), None, id="works"),
        pytest.param({"startup_state": "ready"}, None, id="fields-a-later-release-dropped"),
        pytest.param(
            _ready_payload(status="degraded", degradation_reasons=["persistence_write_error"]),
            None,
            id="device-disk-trouble",
        ),
        pytest.param(_ready_payload(startup_state="starting"), "startup_state", id="starting"),
        pytest.param(
            _ready_payload(startup_error="config unreadable"),
            "startup failed: config unreadable",
            id="startup-error",
        ),
        pytest.param(
            _ready_payload(background_task_failures={"ingest": "boom"}),
            "startup tasks failed",
            id="startup-task-failed",
        ),
        pytest.param(
            _ready_payload(db_corruption_detected=True), "database is corrupt", id="db-corrupt"
        ),
        pytest.param(
            _ready_payload(processing_state="fatal"), "processing loop", id="processing-fatal"
        ),
        pytest.param(["not", "a", "dict"], "not a JSON object", id="not-an-object"),
    ],
)
def test_only_a_version_that_does_not_work_is_rejected(payload: object, reason: str | None) -> None:
    found = not_working_reason(payload)

    if reason is None:
        assert found is None
    else:
        assert found is not None and reason in found


def test_unreachable_server_is_not_healthy() -> None:
    assert is_healthy(_HEALTH_URL) is False


@pytest.fixture
def broken_health_server(request: pytest.FixtureRequest) -> Iterator[str]:
    """A listener that answers every request with ``request.param`` and hangs up."""
    answer: bytes = request.param
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(0.2)
    stopping = threading.Event()

    def _serve() -> None:
        while not stopping.is_set():
            try:
                connection, _address = listener.accept()
            except TimeoutError:
                continue
            with connection:
                connection.recv(4096)
                connection.sendall(answer)

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/api/health"
    finally:
        stopping.set()
        thread.join(timeout=2.0)
        listener.close()


_BROKEN_ANSWERS = [
    pytest.param(
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n"
        b'{"startup_state":',
        id="body-cut-short",
    ),
    pytest.param(b"not http at all\r\n\r\n", id="not-an-http-status-line"),
]


@pytest.mark.parametrize("broken_health_server", _BROKEN_ANSWERS, indirect=True)
def test_a_broken_health_response_is_not_healthy(broken_health_server: str) -> None:
    """An http.client error is not an OSError; it used to escape and end the supervisor."""
    assert is_healthy(broken_health_server) is False


@pytest.mark.parametrize("broken_health_server", _BROKEN_ANSWERS[:1], indirect=True)
def test_the_supervisor_outlives_a_broken_health_response(
    tmp_path: Path, broken_health_server: str
) -> None:
    """It keeps polling and reverts at the deadline, instead of leaving the update unconfirmed."""
    slots = _slots_with_candidate(tmp_path)

    assert _supervise_against(slots, broken_health_server) == "reverted"
    assert slots.active_slot() == "1.0"


_APP = '#!/bin/sh\necho "LABEL $@"\n'


def _run_service(slots: VenvSlots) -> subprocess.CompletedProcess[str]:
    """Start the server the way systemd does: through the routed ``.venv/bin``."""
    return subprocess.run(
        [str(slots.root / "bin" / "vibesensor-server"), "--config", "/etc/x.yaml"],
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_launcher_runs_the_previous_slot_after_repeated_candidate_crashes(
    tmp_path: Path,
) -> None:
    slots = _slots_with_candidate(tmp_path, app_script=_APP)
    _write_pending(slots, starts=MAX_CANDIDATE_STARTS)

    result = _run_service(slots)

    assert result.stdout == "previous --config /etc/x.yaml\n"
    assert slots.active_slot() == "1.0"
    assert (slots.root / REVERTED_FILE).is_file()


def test_launcher_kills_and_reverts_a_candidate_that_stays_unhealthy(tmp_path: Path) -> None:
    slots = _slots_with_candidate(tmp_path, app_script='#!/bin/sh\necho "LABEL"\nexec sleep 20\n')
    _write_pending(slots, deadline_s=0.5)

    result = _run_service(slots)

    assert result.returncode == -signal.SIGKILL
    assert result.stdout == "candidate\n"
    assert slots.active_slot() == "1.0"
    reverted = json.loads((slots.root / REVERTED_FILE).read_text())
    assert reverted["reason"] == "not healthy within 0.5 s of starting"


def test_launcher_confirms_a_candidate_that_becomes_healthy_and_leaves_it_running(
    tmp_path: Path, health_server: tuple[str, dict[str, object]]
) -> None:
    """The path every successful update takes: the detached supervisor confirms it."""
    import time

    url, payload = health_server
    payload.update(_ready_payload())
    slots = _slots_with_candidate(tmp_path, app_script='#!/bin/sh\necho "LABEL"\nexec sleep 30\n')
    _write_pending(slots, health_url=url, deadline_s=20)

    with subprocess.Popen(
        [str(slots.root / "bin" / "vibesensor-server")], stdout=subprocess.PIPE, text=True
    ) as server:
        try:
            assert server.stdout is not None
            assert server.stdout.readline() == "candidate\n"
            deadline = time.monotonic() + 20
            while (slots.root / PENDING_FILE).exists() and time.monotonic() < deadline:
                time.sleep(0.05)

            assert not (slots.root / PENDING_FILE).exists()
            assert server.poll() is None
        finally:
            server.kill()
            server.wait()
            server.stdout.close()
    assert slots.active_slot() == "2.0"
    assert not (slots.root / REVERTED_FILE).exists()
