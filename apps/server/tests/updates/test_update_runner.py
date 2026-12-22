from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from test_support.update_status import build_update_status_harness

from vibesensor.common.command_result import CommandResult
from vibesensor.updates.runner import (
    CommandRunner,
    UpdateCommandExecutor,
)


class _StaticRunner(CommandRunner):
    def __init__(self, *, response: CommandResult) -> None:
        self.calls: list[tuple[list[str], float, dict[str, str] | None, bool]] = []
        self._response = response

    async def run(
        self,
        args: list[str],
        *,
        timeout: float = 30,
        env: dict[str, str] | None = None,
        privileged: bool = False,
    ) -> CommandResult:
        self.calls.append((list(args), timeout, env, privileged))
        return self._response


class _BlockingStream:
    async def read(self, n: int = -1) -> bytes:
        del n
        await asyncio.Event().wait()
        return b""


class _CancellableProcess:
    def __init__(self, *, block_wait: bool = False, ignore_sigterm: bool = False) -> None:
        self.returncode: int | None = None
        self.block_wait = block_wait
        self.ignore_sigterm = ignore_sigterm
        self.terminated = False
        self.stdout = _BlockingStream()
        self.stderr = _BlockingStream()
        self.wait_called = asyncio.Event()
        self._exited = asyncio.Event()
        self.killed = False

    def terminate(self) -> None:
        self.terminated = True
        if not self.ignore_sigterm:
            self.kill()

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        if not self.block_wait:
            self._exited.set()

    async def wait(self) -> int:
        self.wait_called.set()
        if self.block_wait:
            await asyncio.Event().wait()
        if self.returncode is None:
            await self._exited.wait()
        return self.returncode if self.returncode is not None else 0


@pytest.mark.asyncio
@pytest.mark.parametrize("privileged", [False, True], ids=["plain", "privileged-unprefixed"])
async def test_update_command_executor_forwards_the_command_and_returns_its_result(
    tmp_path: Path, privileged: bool
) -> None:
    runner = _StaticRunner(response=CommandResult(returncode=0, stdout="ok\n", stderr=""))
    status = build_update_status_harness(tmp_path / "state.json")
    executor = UpdateCommandExecutor(runner=runner, status=status)

    result = await executor.run(
        ["nmcli", "connection", "up", "x"], phase="checking", timeout=5, privileged=privileged
    )

    assert result == CommandResult(returncode=0, stdout="ok\n", stderr="")
    assert runner.calls == [(["nmcli", "connection", "up", "x"], 5, None, privileged)]


@pytest.mark.asyncio
async def test_privileged_command_reports_missing_helper_socket_without_running_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "ran"
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    monkeypatch.setenv("VIBESENSOR_PRIVILEGED_SOCKET", str(tmp_path / "missing.sock"))

    rc, stdout, stderr = await CommandRunner().run(
        ["touch", str(marker)], timeout=5, privileged=True
    )

    assert (rc, stdout) == (126, "")
    assert "missing.sock is unavailable" in stderr
    assert "install_pi.sh" in stderr
    assert not marker.exists()


@pytest.mark.asyncio
async def test_privileged_command_runs_directly_when_already_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "ran"
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("VIBESENSOR_PRIVILEGED_SOCKET", str(tmp_path / "missing.sock"))

    rc, _stdout, _stderr = await CommandRunner().run(
        ["touch", str(marker)], timeout=5, privileged=True
    )

    assert rc == 0
    assert marker.exists()


@pytest.mark.asyncio
async def test_the_executor_logs_the_redacted_command_its_output_and_exit_code(
    tmp_path: Path,
) -> None:
    status = build_update_status_harness(tmp_path / "state.json")
    runner = _StaticRunner(
        response=CommandResult(
            returncode=7,
            stdout="stdout line\n",
            stderr="psk=mysecretpassword\n",
        ),
    )
    executor = UpdateCommandExecutor(
        runner=runner,
        status=status,
    )

    result = await executor.run(
        [
            "nmcli",
            "connection",
            "modify",
            "VibeSensor-Uplink",
            "wifi-sec.psk",
            "supersecret",
        ],
        phase="connecting_wifi",
        timeout=5,
    )

    assert result.returncode == 7
    assert any(
        line.endswith(
            "[connecting_wifi] $ nmcli connection modify VibeSensor-Uplink wifi-sec.psk ***",
        )
        for line in status.status.log_tail
    )
    assert any("[connecting_wifi] stdout: stdout line" in line for line in status.status.log_tail)
    assert any("[connecting_wifi] stderr: psk=***" in line for line in status.status.log_tail)
    assert any("[connecting_wifi] exit code: 7" in line for line in status.status.log_tail)


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
async def test_a_password_cut_by_the_output_cap_does_not_leak(tmp_path: Path, stream: str) -> None:
    """Output is capped at 500 characters; a password straddling the cap must
    not appear in the log, not even its first characters."""
    password = "Correct-Horse-Battery-Staple"
    status = build_update_status_harness(tmp_path / "state.json")
    status.track_secret(password)
    output = "x" * 480 + password + "\n"
    runner = _StaticRunner(
        response=CommandResult(
            returncode=0,
            stdout=output if stream == "stdout" else "",
            stderr=output if stream == "stderr" else "",
        ),
    )
    executor = UpdateCommandExecutor(runner=runner, status=status)

    await executor.run(["nmcli", "--show-secrets", "connection", "show"], phase="x", timeout=5)
    status.log("wpa: " + "y" * 487 + password)
    status.add_issue("x", "failed", "z" * 492 + password)

    logged = [*status.status.log_tail, *(issue.detail for issue in status.status.issues)]
    assert all(password[:8] not in line for line in logged), logged


@pytest.mark.asyncio
async def test_command_runner_waits_for_killed_process_on_task_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _CancellableProcess()

    async def _fake_create_subprocess_exec(*args, **kwargs):  # type: ignore[no-untyped-def]
        del args, kwargs
        return process

    monkeypatch.setattr(
        "vibesensor.updates.runner.asyncio.create_subprocess_exec",
        _fake_create_subprocess_exec,
    )

    task = asyncio.create_task(CommandRunner().run(["sleep", "60"], timeout=30))
    await asyncio.wait_for(process.wait_called.wait(), timeout=1)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)

    assert process.killed is True
    assert process.wait_called.is_set()


@pytest.mark.asyncio
async def test_command_runner_bounds_wait_after_timeout_kill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _CancellableProcess(block_wait=True)
    monkeypatch.setattr("vibesensor.updates.runner.COMMAND_TERM_GRACE_S", 0.01)

    async def _fake_create_subprocess_exec(*args, **kwargs):  # type: ignore[no-untyped-def]
        del args, kwargs
        return process

    monkeypatch.setattr(
        "vibesensor.updates.runner.COMMAND_KILL_WAIT_S",
        0.01,
    )
    monkeypatch.setattr(
        "vibesensor.updates.runner.asyncio.create_subprocess_exec",
        _fake_create_subprocess_exec,
    )

    result = await CommandRunner().run(["sleep", "60"], timeout=0.01)

    assert result == (124, "", "Command timed out")
    assert process.terminated is True
    assert process.killed is True
    assert process.wait_called.is_set()


@pytest.mark.asyncio
async def test_a_command_that_ignores_sigterm_is_killed_after_the_grace_period(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _CancellableProcess(ignore_sigterm=True)

    async def _fake_create_subprocess_exec(*args, **kwargs):  # type: ignore[no-untyped-def]
        del args, kwargs
        return process

    monkeypatch.setattr("vibesensor.updates.runner.COMMAND_TERM_GRACE_S", 0.01)
    monkeypatch.setattr(
        "vibesensor.updates.runner.asyncio.create_subprocess_exec",
        _fake_create_subprocess_exec,
    )

    result = await CommandRunner().run(["sleep", "60"], timeout=0.01)

    assert result == (124, "", "Command timed out")
    assert (process.terminated, process.killed) == (True, True)


@pytest.mark.asyncio
async def test_command_runner_bounds_stdout_and_stderr_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "vibesensor.updates.runner.COMMAND_OUTPUT_CAPTURE_LIMIT_BYTES",
        16,
    )
    script = (
        "import sys; "
        "sys.stdout.write('out-' + 'A' * 40 + '-tail'); "
        "sys.stderr.write('err-' + 'B' * 40 + '-tail')"
    )

    result = await CommandRunner().run([sys.executable, "-c", script], timeout=5)

    assert result.returncode == 0
    assert result.stdout == "[output truncated to last 16 bytes]\n" + ("A" * 11) + "-tail"
    assert result.stderr == "[output truncated to last 16 bytes]\n" + ("B" * 11) + "-tail"


@pytest.mark.asyncio
async def test_command_runner_returns_the_exit_code_and_the_output_tail_written_piece_by_piece(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("vibesensor.updates.runner.COMMAND_OUTPUT_CAPTURE_LIMIT_BYTES", 64)
    script = (
        "import os, sys, time\n"
        "for i in range(30):\n"
        "    sys.stdout.write(f'{i:02d}|'); sys.stdout.flush(); time.sleep(0.002)\n"
        "sys.stderr.write(os.environ['UPDATE_STEP'] + ' on ' + os.environ['PATH'][:1])\n"
        "sys.exit(3)\n"
    )

    rc, stdout, stderr = await CommandRunner().run(
        [sys.executable, "-c", script], timeout=10, env={"UPDATE_STEP": "pip"}
    )

    assert rc == 3
    written = "".join(f"{i:02d}|" for i in range(30))
    assert stdout == "[output truncated to last 64 bytes]\n" + written[-64:]
    # env adds to the server's environment instead of replacing it.
    assert stderr == "pip on /"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("make_command", "expected_rc", "expected_stderr"),
    [
        (lambda tmp: str(tmp / "no-such-tool"), 127, "Command not found: {cmd}"),
        (lambda tmp: str(tmp), 1, "Permission denied"),
    ],
    ids=["missing", "not-executable"],
)
async def test_a_command_that_cannot_start_is_a_failed_result_not_an_exception(
    tmp_path: Path,
    make_command: Callable[[Path], str],
    expected_rc: int,
    expected_stderr: str,
) -> None:
    cmd = make_command(tmp_path)

    rc, stdout, stderr = await CommandRunner().run([cmd, "--version"], timeout=5)

    assert (rc, stdout) == (expected_rc, "")
    assert expected_stderr.format(cmd=cmd) in stderr


_SMOKE_VALIDATOR_WITH_A_SLEEPING_SERVER = """
import subprocess, sys
from pathlib import Path
from vibesensor.updates import isolated_server_runtime as runtime
from vibesensor.updates.releases import release_validation as validation

pid_file = Path(sys.argv[1])

def start_server(config_path, **kwargs):
    # Stands in for the release's server: never healthy, in its own session.
    server = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
    )
    pid_file.write_text(str(server.pid))
    return server

runtime.start_server_subprocess = start_server
validation.validate_packaged_static_assets = lambda: Path(".")
validation.build_release_smoke_config = lambda *args, **kwargs: Path("unused.yaml")
sys.exit(validation.main(
    ["smoke-server", "--config", "unused.yaml", "--port", "9", "--timeout", "100"]
))
"""


def _process_is_running(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state != "Z"


@pytest.mark.asyncio
@pytest.mark.skipif(not Path("/proc").is_dir(), reason="reads process state from /proc")
@pytest.mark.parametrize("ending", ["cancel", "timeout"])
async def test_stopping_the_smoke_validator_stops_its_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    """Cancelling an update, or the smoke test timing out, must not leave the
    release's server running: it would hold the smoke port (failing every
    later update) and run from a slot that is being deleted."""
    monkeypatch.setattr("vibesensor.updates.runner.COMMAND_KILL_WAIT_S", 5.0)
    pid_file = tmp_path / "server.pid"
    command = [sys.executable, "-c", _SMOKE_VALIDATOR_WITH_A_SLEEPING_SERVER, str(pid_file)]
    timeout = 60.0 if ending == "cancel" else 4.0
    task = asyncio.create_task(CommandRunner().run(command, timeout=timeout))
    for _ in range(300):
        if pid_file.exists() and pid_file.read_text():
            break
        await asyncio.sleep(0.02)
    server_pid = int(pid_file.read_text())
    assert _process_is_running(server_pid)

    if ending == "cancel":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        assert (await task).returncode == 124

    for _ in range(100):
        if not _process_is_running(server_pid):
            break
        await asyncio.sleep(0.02)
    try:
        assert not _process_is_running(server_pid)
    finally:
        if _process_is_running(server_pid):
            os.killpg(server_pid, 9)


@pytest.mark.asyncio
async def test_a_background_child_holding_the_output_open_cannot_outlast_the_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command exits at once, but a child it left behind keeps stdout open;
    the timeout still bounds the call instead of the child's lifetime, and the
    server does not keep that output's pipes open for as long as the child runs."""
    real_exec = asyncio.create_subprocess_exec

    async def _exec_that_exits_before_the_wait(*args, **kwargs):  # type: ignore[no-untyped-def]
        # asyncio's wait() returns at once for a process whose exit it has already
        # seen, and otherwise only once its pipes close: make the first case certain.
        proc = await real_exec(*args, **kwargs)
        while proc.returncode is None:
            await asyncio.sleep(0.01)
        return proc

    monkeypatch.setattr(
        "vibesensor.updates.runner.asyncio.create_subprocess_exec",
        _exec_that_exits_before_the_wait,
    )
    pid_file = tmp_path / "child.pid"
    script = f'sleep 30 & echo $! > "{pid_file}"; echo started; exit 0'
    loop = asyncio.get_running_loop()
    open_fds = len(os.listdir("/proc/self/fd"))
    started = loop.time()
    try:
        result = await asyncio.wait_for(
            CommandRunner().run(["sh", "-c", script], timeout=0.3), timeout=3
        )
        elapsed = loop.time() - started
        await asyncio.sleep(0)  # a closed pipe releases its descriptor on the next loop turn
        open_fds_after = len(os.listdir("/proc/self/fd"))
    finally:
        if pid_file.exists():
            with contextlib.suppress(ProcessLookupError, ValueError):
                os.kill(int(pid_file.read_text()), signal.SIGKILL)

    assert result == (124, "", "Command timed out")
    assert elapsed < 1.5
    assert open_fds_after == open_fds
