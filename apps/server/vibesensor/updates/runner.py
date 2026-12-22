"""Run updater commands: the subprocess runner, and the executor that logs each command."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os

from vibesensor.common.command_result import CommandResult
from vibesensor.common.privileged_helper import (
    UPDATE_HELPER,
    PrivilegedHelperUnavailableError,
    run_privileged_async,
)
from vibesensor.updates.status.tracker import UpdateStatusTracker

LOGGER = logging.getLogger(__name__)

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
    "CommandRunner",
    "UpdateCommandExecutor",
]


async def _stop_process(proc: asyncio.subprocess.Process) -> None:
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
    try:
        await asyncio.wait_for(proc.wait(), timeout=COMMAND_KILL_WAIT_S)
    except ProcessLookupError:
        pass
    except TimeoutError:
        LOGGER.warning("Killed command process did not exit within %.1fs.", COMMAND_KILL_WAIT_S)


async def _read_output_tail(stream: asyncio.StreamReader | None) -> str:
    """Read *stream* to its end, keeping only the last bytes of a long output."""
    if stream is None:
        return ""
    limit = COMMAND_OUTPUT_CAPTURE_LIMIT_BYTES
    tail = bytearray()
    truncated = False
    while chunk := await stream.read(8192):
        tail += chunk
        if len(tail) > limit:
            del tail[:-limit]
            truncated = True
    text = tail.decode(errors="replace")
    return f"[output truncated to last {limit} bytes]\n{text}" if truncated else text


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
    ) -> CommandResult:
        """Run *args*; a command that cannot start or times out is a failed result.

        ``privileged`` commands run as root. Unless the server already is root,
        they go to the privileged helper socket, which runs them through the
        updater allowlist wrapper (``env`` does not apply there).
        """
        if privileged and os.geteuid() != 0:
            try:
                return await run_privileged_async(UPDATE_HELPER, args, timeout_s=timeout)
            except PrivilegedHelperUnavailableError as exc:
                return CommandResult(126, "", str(exc))
        try:
            return await _run_subprocess(args, timeout=timeout, env=env)
        except FileNotFoundError:
            LOGGER.warning("Updater command not found", exc_info=True)
            return CommandResult(127, "", f"Command not found: {args[0]}")
        except OSError as exc:
            return CommandResult(1, "", str(exc))


async def _run_subprocess(
    args: list[str], *, timeout: float, env: dict[str, str] | None
) -> CommandResult:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, **env} if env else None,
    )
    output = asyncio.gather(_read_output_tail(proc.stdout), _read_output_tail(proc.stderr))
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    try:
        returncode = await asyncio.wait_for(proc.wait(), timeout=timeout)
        # A child the command left running can hold its output open after it
        # exits (and wait() returns at once for an exit asyncio already saw):
        # the timeout bounds reading the output too, not that child's lifetime.
        drain_s = max(deadline - loop.time(), COMMAND_OUTPUT_DRAIN_MIN_S)
        stdout, stderr = await asyncio.wait_for(output, timeout=drain_s)
    except (TimeoutError, asyncio.CancelledError) as exc:
        # Stop the subprocess so it doesn't outlive the command or the cancelled task.
        await _stop_process(proc)
        output.cancel()
        await asyncio.gather(output, return_exceptions=True)
        _close_output_pipes(proc)
        if isinstance(exc, asyncio.CancelledError):
            raise
        # The command line may carry credentials; the status reporter logs a redacted copy.
        LOGGER.warning("Updater command timed out after %.0fs", timeout)
        return CommandResult(124, "", "Command timed out")
    return CommandResult(returncode, stdout, stderr)


class UpdateCommandExecutor:
    """Execute updater commands, logging each command and its output to *status*.

    The status tracker redacts and caps every line it logs.
    """

    __slots__ = ("_runner", "_status")

    def __init__(self, *, runner: CommandRunner, status: UpdateStatusTracker) -> None:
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
    ) -> CommandResult:
        self._status.log_command(phase, args)
        result = await self._runner.run(args, timeout=timeout, env=env, privileged=privileged)
        if stdout := result.stdout.strip():
            self._status.log(f"[{phase}] stdout: {stdout}")
        if stderr := result.stderr.strip():
            self._status.log(f"[{phase}] stderr: {stderr}")
        if result.returncode != 0:
            self._status.log(f"[{phase}] exit code: {result.returncode}")
        return result
