"""Boot check for A/B venv slots: run, confirm, or revert a freshly installed release.

The updater copies this file into every slot as ``<slot>/bin/vibesensor-server``
(next to the real console script, renamed ``vibesensor-server.app``). systemd
starts it through ``.venv/bin -> current/bin``, so it always runs as the active
slot. The copy comes from the release that *installed* the slot, so a broken
candidate never judges itself. It must stay stdlib-only and runs as
``python -IS``.

While ``boot-pending.json`` names the active slot as the candidate:

- each start increments ``starts``; on start number ``MAX_CANDIDATE_STARTS + 1``
  (the candidate kept crashing) it flips ``current`` back to ``previous`` and
  runs that slot instead,
- a detached supervisor polls the health URL; when the server works (see
  :func:`not_working_reason`: started, no failed startup task, database intact
  unless it was already damaged before the update, processing loop running;
  sensor and device warnings do not count) it deletes
  the marker (confirmed), and when ``deadline_s`` passes first it flips
  back, records ``boot-reverted.json``, and SIGKILLs the server so systemd
  (``Restart=on-failure``) restarts into the previous slot.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from http.client import HTTPException
from pathlib import Path
from urllib.request import urlopen

PENDING_FILE = "boot-pending.json"
REVERTED_FILE = "boot-reverted.json"
CURRENT_LINK = "current"
SLOTS_DIR = "slots"
SERVER_APP = "vibesensor-server.app"
MAX_CANDIDATE_STARTS = 2
# Counted from before the server is exec'ed. Longer than the release smoke test's
# timeout (venv_install.SMOKE_TIMEOUT_S, 90 s): a version accepted by the smoke
# test must not be reverted for starting as slowly here. The installer adds time
# for checking a large history database (venv_install.boot_deadline_s).
HEALTH_DEADLINE_S = 150.0
_POLL_INTERVAL_S = 2.0


@dataclass(frozen=True)
class PendingBoot:
    """A switched-to candidate slot that has not yet proven it boots healthy."""

    candidate: str
    previous: str
    health_url: str
    starts: int = 0
    deadline_s: float = HEALTH_DEADLINE_S
    db_corrupt_before: bool = False
    """The running version already reported the history DB corrupt when it armed
    this check. The previous version would find it corrupt too, so corruption
    alone is then no reason to revert."""


def _log(message: str) -> None:
    print(f"boot-check: {message}", file=sys.stderr, flush=True)


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_json_atomic(path: Path, payload: Mapping[str, object]) -> None:
    """Durably replace *path* with *payload* (temp file, fsync, rename)."""
    tmp = path.with_name(f".{path.name}.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def switch_current(root: Path, slot: str) -> None:
    """Atomically point ``<root>/current`` at ``slots/<slot>``."""
    tmp = root / f".{CURRENT_LINK}.tmp"
    tmp.unlink(missing_ok=True)
    os.symlink(f"{SLOTS_DIR}/{slot}", tmp)
    os.replace(tmp, root / CURRENT_LINK)
    _fsync_dir(root)


def read_pending(root: Path) -> PendingBoot | None:
    try:
        data: object = json.loads((root / PENDING_FILE).read_text(encoding="utf-8"))
        # The file is ours, but a torn or hand-edited one must not pass for a pending boot.
        if not (
            isinstance(data, dict)
            and isinstance(data.get("candidate"), str)
            and isinstance(data.get("previous"), str)
        ):
            return None
        pending = PendingBoot(**data)
    except (OSError, ValueError, TypeError):
        return None
    # A wrong type would crash every start (comparing starts, polling the URL).
    if not (
        _is_number(pending.starts, int)
        and _is_number(pending.deadline_s, (int, float))
        and isinstance(pending.health_url, str)
        and isinstance(pending.db_corrupt_before, bool)
    ):
        return None
    return pending


def _is_number(value: object, kinds: type | tuple[type, ...]) -> bool:
    return isinstance(value, kinds) and not isinstance(value, bool)


def revert(root: Path, pending: PendingBoot, reason: str) -> None:
    """Make ``previous`` active again and record why the candidate was rejected."""
    switch_current(root, pending.previous)
    write_json_atomic(
        root / REVERTED_FILE,
        {
            "candidate": pending.candidate,
            "previous": pending.previous,
            "reason": reason,
            "at": time.time(),
        },
    )
    (root / PENDING_FILE).unlink(missing_ok=True)
    _log(f"reverted {pending.candidate} -> {pending.previous}: {reason}")


def prepare_boot(root: Path, slot: str) -> tuple[str, PendingBoot | None]:
    """Return the slot to run and, when it is an unconfirmed candidate, its marker."""
    pending = read_pending(root)
    if pending is None:
        return slot, None
    if pending.candidate != slot:
        # The switch to the candidate never happened or was already undone.
        (root / PENDING_FILE).unlink(missing_ok=True)
        return slot, None
    if not (root / SLOTS_DIR / pending.previous / "bin" / SERVER_APP).is_file():
        _log(f"previous slot {pending.previous} is missing; keeping {slot} without a check")
        (root / PENDING_FILE).unlink(missing_ok=True)
        return slot, None
    if pending.starts >= MAX_CANDIDATE_STARTS:
        revert(root, pending, f"server exited {pending.starts} times before becoming healthy")
        return pending.previous, None
    started = PendingBoot(**{**asdict(pending), "starts": pending.starts + 1})
    write_json_atomic(root / PENDING_FILE, asdict(started))
    _log(f"starting candidate {slot} (start {started.starts}/{MAX_CANDIDATE_STARTS})")
    return slot, started


def not_working_reason(payload: object, *, db_corrupt_before: bool = False) -> str | None:
    """Why an ``/api/health`` payload shows a server that does not work yet, or None.

    Judges only the new version itself: it finished starting, no startup task
    failed, its database is intact, and its processing loop runs. A database
    that was already corrupt before the update (*db_corrupt_before*) does not
    count: the previous version would find it corrupt too. It ignores
    the overall ``status``, because ``warn`` and ``degraded`` also cover sensors
    and the device (dropped frames, no GPS receiver, a sensor still to be
    flashed, an outdated root side), and going back to the previous version
    fixes none of those. A field missing from the payload counts as fine, so a
    later release can drop one without being reverted. The release smoke test
    (``releases/release_validation.py``) uses the same rule.
    """

    if not isinstance(payload, dict):
        return "the health response is not a JSON object"
    if payload.get("startup_state") != "ready":
        return f"startup_state is {payload.get('startup_state')!r}"
    if payload.get("startup_error"):
        return f"startup failed: {payload['startup_error']}"
    if payload.get("background_task_failures"):
        return f"startup tasks failed: {payload['background_task_failures']}"
    if payload.get("db_corruption_detected") and not db_corrupt_before:
        return "the history database is corrupt"
    if payload.get("processing_state", "ok") != "ok":
        return f"the processing loop is {payload['processing_state']}"
    return None


def is_healthy(url: str, *, db_corrupt_before: bool = False) -> bool:
    """True when the server at *url* answers and :func:`not_working_reason` finds nothing."""
    try:
        with urlopen(url, timeout=3.0) as response:
            payload = json.load(response)
    # HTTPException (a body cut short, a garbled status line) is not an OSError;
    # escaping here it would end the supervisor and leave the update unconfirmed.
    except (OSError, ValueError, HTTPException):
        return False
    return not_working_reason(payload, db_corrupt_before=db_corrupt_before) is None


def _alive(pid: int, kill: Callable[[int, int], None]) -> bool:
    try:
        kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def supervise(
    root: Path,
    pending: PendingBoot,
    server_pid: int,
    *,
    probe: Callable[[str], bool] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    kill: Callable[[int, int], None] = os.kill,
) -> str:
    """Confirm the candidate once healthy, or revert it at the deadline.

    *probe* defaults to :func:`is_healthy` with the marker's ``db_corrupt_before``.
    """
    if probe is None:
        db_corrupt_before = pending.db_corrupt_before

        def probe(url: str) -> bool:
            return is_healthy(url, db_corrupt_before=db_corrupt_before)

    deadline = clock() + pending.deadline_s
    while clock() < deadline:
        if not _alive(server_pid, kill):
            return "server-exited"  # systemd restarts it; the next start decides.
        if probe(pending.health_url):
            (root / PENDING_FILE).unlink(missing_ok=True)
            _log(f"candidate {pending.candidate} is healthy; update confirmed")
            return "confirmed"
        sleep(_POLL_INTERVAL_S)
    revert(root, pending, f"not healthy within {pending.deadline_s:g} s of starting")
    kill(server_pid, signal.SIGKILL)
    return "reverted"


def _spawn_supervisor(root: Path, pending: PendingBoot) -> None:
    server_pid = os.getpid()
    child = os.fork()
    if child:
        os.waitpid(child, 0)
        return
    if os.fork():
        os._exit(0)
    try:
        supervise(root, pending, server_pid)
    except Exception as exc:  # last resort: nothing above this detached process logs it
        _log(f"supervisor failed: {exc!r}")
    finally:
        os._exit(0)


def main() -> None:
    slot_dir = Path(__file__).resolve().parent.parent
    root = slot_dir.parent.parent
    run_slot, pending = prepare_boot(root, slot_dir.name)
    if pending is not None:
        _spawn_supervisor(root, pending)
    app = root / SLOTS_DIR / run_slot / "bin" / SERVER_APP
    os.execv(app, [str(app), *sys.argv[1:]])


if __name__ == "__main__":
    main()
