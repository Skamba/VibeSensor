"""Command runner abstraction, executor, and log-redaction helpers."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from vibesensor.common.privileged_helper import (
    UPDATE_HELPER,
    PrivilegedHelperUnavailableError,
    run_privileged_async,
)

LOGGER = logging.getLogger(__name__)
if TYPE_CHECKING:
    from vibesensor.updates.status.tracker import UpdateStatusTracker

# A stopped command first gets SIGTERM, so it can clean up what it started
# (the smoke validator stops its server, up to 15 s); SIGKILL after this.
COMMAND_TERM_GRACE_S = 20.0
COMMAND_KILL_WAIT_S = 5.0
COMMAND_OUTPUT_CAPTURE_LIMIT_BYTES = 64 * 1024
# Least time left to read a command's remaining output once it has exited.
COMMAND_OUTPUT_DRAIN_MIN_S = 0.5
NMCLI_TIMEOUT_S = 30.0

__all__ = [
    "COMMAND_KILL_WAIT_S",
    "COMMAND_TERM_GRACE_S",
    "COMMAND_OUTPUT_CAPTURE_LIMIT_BYTES",
    "COMMAND_OUTPUT_DRAIN_MIN_S",
    "NMCLI_TIMEOUT_S",
    "CommandExecutionResult",
    "CommandRunner",
    "UpdateCommandExecutor",
    "sanitize_log_line",
]

# ---------------------------------------------------------------------------
# Log sanitisation
# ---------------------------------------------------------------------------


_CREDENTIAL_RE = re.compile(r"(?i)(psk|password|secret|key)\s*[=:]\s*\S+")


def sanitize_log_line(line: str) -> str:
    """Remove potential credential leaks from log lines."""
    line = _CREDENTIAL_RE.sub(r"\1=***", line)
    return line[:500]


# ---------------------------------------------------------------------------
# Command runner
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CommandExecutionResult:
    """One completed updater command execution."""

    returncode: int
    stdout: str
    stderr: str

    @property
    def failure_reason(self) -> str:
        """What a failed command printed, or its exit code when it printed nothing."""
        return (self.stderr or self.stdout).strip() or f"exit {self.returncode}"


async def _kill_process(
    proc: asyncio.subprocess.Process,
    *,
    wait_timeout_s: float | None = None,
) -> None:
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=COMMAND_TERM_GRACE_S)
        return
    except ProcessLookupError:
        return
    except TimeoutError:
        LOGGER.warning(
            "Command did not exit within %.1fs of SIGTERM; killing.", COMMAND_TERM_GRACE_S
        )
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()
    kill_wait_s = COMMAND_KILL_WAIT_S if wait_timeout_s is None else wait_timeout_s
    try:
        await asyncio.wait_for(proc.wait(), timeout=kill_wait_s)
    except ProcessLookupError:
        pass
    except TimeoutError:
        LOGGER.warning("Killed command process did not exit within %.1fs.", kill_wait_s)


def _append_bounded(buffer: bytearray, chunk: bytes, *, limit_bytes: int) -> bool:
    if limit_bytes <= 0:
        buffer.clear()
        return bool(chunk)
    if len(chunk) >= limit_bytes:
        buffer[:] = chunk[-limit_bytes:]
        return True
    buffer.extend(chunk)
    excess = len(buffer) - limit_bytes
    if excess > 0:
        del buffer[:excess]
        return True
    return False


async def _read_bounded_stream(
    stream: asyncio.StreamReader | None,
    *,
    limit_bytes: int,
) -> tuple[bytes, bool]:
    if stream is None:
        return (b"", False)
    buffer = bytearray()
    truncated = False
    while chunk := await stream.read(8192):
        truncated = _append_bounded(buffer, chunk, limit_bytes=limit_bytes) or truncated
    return (bytes(buffer), truncated)


def _decode_command_output(data: bytes, *, truncated: bool, limit_bytes: int) -> str:
    decoded = data.decode(errors="replace")
    if not truncated:
        return decoded
    return f"[output truncated to last {limit_bytes} bytes]\n{decoded}"


async def _cancel_output_tasks(
    *tasks: asyncio.Task[tuple[bytes, bool]] | None,
) -> None:
    pending_tasks = [task for task in tasks if task is not None and not task.done()]
    for task in pending_tasks:
        task.cancel()
    if pending_tasks:
        await asyncio.gather(*pending_tasks, return_exceptions=True)


def _close_output_pipes(proc: asyncio.subprocess.Process) -> None:
    """Close the command's output pipes after a timeout or cancellation.

    A child the command left running still holds their write ends, so they
    would never reach EOF: unclosed, their read ends leak for the server's
    lifetime. asyncio's Process has no public close, hence its transport.
    """
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        transport.close()


class CommandRunner:
    """Execute shell commands.  Override for testing."""

    async def run(
        self,
        args: list[str],
        *,
        timeout: float = 30,
        env: dict[str, str] | None = None,
        privileged: bool = False,
    ) -> tuple[int, str, str]:
        """Return (returncode, stdout, stderr).

        ``privileged`` commands run as root. Unless the server already is root,
        they go to the privileged helper socket, which runs them through the
        updater allowlist wrapper (``env`` does not apply there).
        """
        if privileged and os.geteuid() != 0:
            return await _run_privileged(args, timeout=timeout)
        merged_env = {**os.environ, **env} if env else None
        proc: asyncio.subprocess.Process | None = None
        stdout_task: asyncio.Task[tuple[bytes, bool]] | None = None
        stderr_task: asyncio.Task[tuple[bytes, bool]] | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=merged_env,
            )
            stdout_task = asyncio.create_task(
                _read_bounded_stream(
                    proc.stdout,
                    limit_bytes=COMMAND_OUTPUT_CAPTURE_LIMIT_BYTES,
                ),
            )
            stderr_task = asyncio.create_task(
                _read_bounded_stream(
                    proc.stderr,
                    limit_bytes=COMMAND_OUTPUT_CAPTURE_LIMIT_BYTES,
                ),
            )
            deadline = asyncio.get_running_loop().time() + timeout
            await asyncio.wait_for(proc.wait(), timeout=timeout)
            # A child the command left running can hold its output open after it
            # exits (and wait() returns at once for an exit asyncio already saw):
            # the timeout bounds reading the output too, not that child's lifetime.
            drain_s = max(deadline - asyncio.get_running_loop().time(), COMMAND_OUTPUT_DRAIN_MIN_S)
            (
                (stdout_bytes, stdout_truncated),
                (stderr_bytes, stderr_truncated),
            ) = await asyncio.wait_for(asyncio.gather(stdout_task, stderr_task), timeout=drain_s)
            return (
                proc.returncode if proc.returncode is not None else 0,
                _decode_command_output(
                    stdout_bytes,
                    truncated=stdout_truncated,
                    limit_bytes=COMMAND_OUTPUT_CAPTURE_LIMIT_BYTES,
                ),
                _decode_command_output(
                    stderr_bytes,
                    truncated=stderr_truncated,
                    limit_bytes=COMMAND_OUTPUT_CAPTURE_LIMIT_BYTES,
                ),
            )
        except TimeoutError:
            if proc is not None:
                await _kill_process(proc)
            await _cancel_output_tasks(stdout_task, stderr_task)
            if proc is not None:
                _close_output_pipes(proc)
            # The command line may carry credentials; the status reporter logs a redacted copy.
            LOGGER.warning("Updater command timed out after %.0fs", timeout)
            return (124, "", "Command timed out")
        except asyncio.CancelledError:
            # Kill the subprocess so it doesn't outlive the cancelled task.
            if proc is not None:
                await _kill_process(proc)
            await _cancel_output_tasks(stdout_task, stderr_task)
            if proc is not None:
                _close_output_pipes(proc)
            raise
        except FileNotFoundError:
            LOGGER.warning("Updater command not found", exc_info=True)
            return (127, "", f"Command not found: {args[0]}")
        except OSError as exc:
            return (1, "", str(exc))


async def _run_privileged(args: list[str], *, timeout: float) -> tuple[int, str, str]:
    try:
        result = await run_privileged_async(UPDATE_HELPER, args, timeout_s=timeout)
    except PrivilegedHelperUnavailableError as exc:
        return (126, "", str(exc))
    return (result.returncode, result.stdout, result.stderr)


# ---------------------------------------------------------------------------
# Command executor
# ---------------------------------------------------------------------------

_SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "psk",
        "secret",
        "key",
        "wifi-sec.psk",
        "802-11-wireless-security.psk",
    },
)


class UpdateCommandExecutor:
    """Execute updater commands, logging each command and its output to *status*.

    The logged command line is redacted; output and the command are capped at 500
    characters. Without *status* nothing is logged.
    """

    __slots__ = ("_runner", "_status")

    def __init__(
        self,
        *,
        runner: CommandRunner,
        status: UpdateStatusTracker | None = None,
    ) -> None:
        self._runner = runner
        self._status = status

    async def run(
        self,
        args: list[str],
        *,
        timeout: float,
        phase: str,
        privileged: bool = False,
        env: dict[str, str] | None = None,
    ) -> CommandExecutionResult:
        if (status := self._status) is not None:
            # Redact before capping: a secret cut by the cap no longer matches.
            command = status.redact(" ".join(status.redacted_args(args, set(_SENSITIVE_KEYS))))
            if len(command) > 500:
                command = f"{command[:497]}..."
            status.log(f"[{phase}] $ {command or '<empty>'}")
        rc, stdout, stderr = await self._runner.run(
            args, timeout=timeout, env=env, privileged=privileged
        )
        result = CommandExecutionResult(returncode=rc, stdout=stdout, stderr=stderr)
        if status is not None:
            if stdout_s := status.redact(stdout.strip()):
                status.log(f"[{phase}] stdout: {stdout_s[:500]}")
            if stderr_s := status.redact(stderr.strip()):
                status.log(f"[{phase}] stderr: {stderr_s[:500]}")
            if rc != 0:
                status.log(f"[{phase}] exit code: {rc}")
        return result
