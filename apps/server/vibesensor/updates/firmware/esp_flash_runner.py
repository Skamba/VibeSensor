"""Subprocess runner for streaming ESP flash command output."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable

LOGGER = logging.getLogger(__name__)
FLASH_CANCELLED_RETURN_CODE = 130
FLASH_TIMEOUT_RETURN_CODE = 124
FLASH_SHUTDOWN_WAIT_S = 5.0

__all__ = [
    "FLASH_CANCELLED_RETURN_CODE",
    "FLASH_SHUTDOWN_WAIT_S",
    "FLASH_TIMEOUT_RETURN_CODE",
    "run_flash_command",
]


async def _terminate_process(proc: asyncio.subprocess.Process) -> None:
    proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=FLASH_SHUTDOWN_WAIT_S)
    except TimeoutError:
        LOGGER.warning("Process did not exit after SIGTERM; sending SIGKILL.")
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()


async def run_flash_command(
    args: list[str],
    *,
    cwd: str,
    line_cb: Callable[[str], None],
    cancel_event: asyncio.Event,
    timeout_s: float,
) -> int:
    """Run one flash subprocess, streaming its output lines until exit, cancel, or timeout."""

    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    assert proc.stdout is not None  # noqa: S101 - PIPE always sets it
    started_at = time.monotonic()
    while proc.returncode is None:
        if cancel_event.is_set():
            line_cb("Flash cancelled by request")
            await _terminate_process(proc)
            return FLASH_CANCELLED_RETURN_CODE
        if time.monotonic() - started_at > timeout_s:
            line_cb(f"Command timed out after {int(timeout_s)}s")
            await _terminate_process(proc)
            return FLASH_TIMEOUT_RETURN_CODE
        try:
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=0.25)
        except TimeoutError:
            continue
        if not line:
            await proc.wait()
            break
        line_cb(line.decode("utf-8", errors="replace").rstrip("\n"))
    return proc.returncode or 0
