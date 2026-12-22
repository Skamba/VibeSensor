"""Runtime prerequisite validation for OTA updates."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from vibesensor.common.exceptions import UpdatePreparationError
from vibesensor.updates.models import UpdateRequest, UpdateTransport
from vibesensor.updates.runner import UpdateCommandExecutor
from vibesensor.updates.status.tracker import UpdateStatusTracker
from vibesensor.updates.venv_slots import VenvSlots

_PRIVILEGE_PROBE_ARGS = ["python3", "-c", "pass"]
"""Harmless command the updater allowlist accepts; proves the privileged path works."""

MIN_FREE_DISK_BYTES = 600 * 1024 * 1024
"""Room for one more venv slot (the pruned previous slot is not counted)."""


def _fail_validation(
    message: str,
    detail: str = "",
) -> UpdatePreparationError:
    return UpdatePreparationError(message, phase="validating", detail=detail)


def _disk_check_path(venv_root: Path) -> Path:
    """Return the nearest existing directory on the venv's filesystem."""

    for candidate in (venv_root, *venv_root.parents):
        if candidate.exists():
            return candidate
    return Path("/")


async def validate_prerequisites(
    *,
    commands: UpdateCommandExecutor,
    status: UpdateStatusTracker,
    slots: VenvSlots,
    request: UpdateRequest,
) -> None:
    """Validate tool availability, privilege access, slot state, and disk space."""
    if request.transport == UpdateTransport.wifi:
        status.log(f"Starting update with SSID: {request.ssid}")
    else:
        status.log("Starting update using existing USB internet")
    for tool in ("nmcli", "python3"):
        if not shutil.which(tool):
            raise _fail_validation(f"Required tool not found: {tool}")

    if os.geteuid() != 0:
        result = await commands.run(
            _PRIVILEGE_PROBE_ARGS,
            phase="validating",
            timeout=5,
            privileged=True,
        )
        if result.returncode != 0:
            raise _fail_validation(
                "Insufficient privileges",
                (
                    "The privileged helper could not run updater commands "
                    f"({result.failure_reason}). "
                    "In dev/Docker environments, hotspot management is not available."
                ),
            )

    pending = slots.pending_boot()
    if pending is not None and pending.candidate == slots.active_slot():
        raise _fail_validation(
            "The previous update is still being verified",
            f"Version {pending.candidate} is in its boot check; try again in a minute",
        )

    try:
        free_bytes = shutil.disk_usage(_disk_check_path(slots.root)).free
    except OSError as exc:
        raise _fail_validation("Could not verify free disk space", str(exc)) from exc
    if free_bytes < MIN_FREE_DISK_BYTES:
        mib = 1024 * 1024
        raise _fail_validation(
            f"Insufficient disk space: {free_bytes // mib} MiB free, "
            f"{MIN_FREE_DISK_BYTES // mib} MiB required",
        )
