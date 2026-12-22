"""The server-side privileged helper client against the real root-side helper script."""

from __future__ import annotations

import json
import shutil
import socket
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_support.privileged_socket import serve_privileged_helper
from test_support.root_helpers import load_root_helper

from vibesensor.common.command_result import CommandResult
from vibesensor.common.privileged_helper import (
    UPDATE_HELPER,
    PrivilegedHelperUnavailableError,
    run_privileged,
    run_privileged_async,
)


@pytest.fixture
def helper_socket(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with serve_privileged_helper() as socket_path:
        monkeypatch.setenv("VIBESENSOR_PRIVILEGED_SOCKET", str(socket_path))
        yield socket_path


def test_run_privileged_returns_the_allowlisted_command_result(helper_socket: Path) -> None:
    del helper_socket
    assert run_privileged(UPDATE_HELPER, ["python3", "-c", "pass"], timeout_s=10) == (
        CommandResult(returncode=0, stdout="", stderr="")
    )


@pytest.mark.asyncio
async def test_run_privileged_async_relays_the_allowlist_rejection(helper_socket: Path) -> None:
    del helper_socket
    result = await run_privileged_async(UPDATE_HELPER, ["bash", "-c", "id"], timeout_s=10)

    assert result.returncode == 126
    assert result.stdout == ""
    assert "command 'bash' is not allowed" in result.stderr


@pytest.mark.asyncio
async def test_missing_socket_raises_unavailable_with_install_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBESENSOR_PRIVILEGED_SOCKET", str(tmp_path / "missing.sock"))

    with pytest.raises(PrivilegedHelperUnavailableError, match="install_pi.sh"):
        run_privileged(UPDATE_HELPER, ["python3", "-c", "pass"], timeout_s=5)
    with pytest.raises(PrivilegedHelperUnavailableError, match="missing.sock is unavailable"):
        await run_privileged_async(UPDATE_HELPER, ["python3", "-c", "pass"], timeout_s=5)


def _serve_once(socket_path: Path, reply: bytes) -> threading.Thread:
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(socket_path))
    server.listen()

    def _answer() -> None:
        with server, server.accept()[0] as conn:
            conn.recv(65536)
            conn.sendall(reply)

    thread = threading.Thread(target=_answer, daemon=True)
    thread.start()
    return thread


@pytest.mark.parametrize("reply", [b"", b"not json\n", b'{"returncode": "0"}\n'])
def test_malformed_helper_reply_is_reported_as_invalid_response(
    reply: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    socket_path = Path(tempfile.mkdtemp(prefix="vs-priv-")) / "helper.sock"
    monkeypatch.setenv("VIBESENSOR_PRIVILEGED_SOCKET", str(socket_path))
    thread = _serve_once(socket_path, reply)
    try:
        with pytest.raises(PrivilegedHelperUnavailableError, match="invalid response"):
            run_privileged(UPDATE_HELPER, ["python3", "-c", "pass"], timeout_s=5)
    finally:
        thread.join(timeout=5)
        shutil.rmtree(socket_path.parent)


_NON_ASCII_OUTPUT = (
    "import sys; sys.stdout.write('\\u00e9' * 70000); sys.stderr.write('\\U0001f600' * 70000)"
)


@pytest.mark.asyncio
async def test_a_command_with_long_non_ascii_output_still_returns_its_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The helper keeps the last 64 Ki characters of each stream and writes
    them as escaped JSON; two such streams outgrew the bytes the client read,
    so the command's result was reported as a broken helper."""
    helper = load_root_helper("vibesensor_privileged_helper.py")
    response = helper.run_request(Path(sys.executable), ["-c", _NON_ASCII_OUTPUT], 30)
    reply = (json.dumps(response) + "\n").encode()  # as the helper's main() writes it
    expected = CommandResult(returncode=0, stdout="\u00e9" * 65536, stderr="\U0001f600" * 65536)
    socket_path = Path(tempfile.mkdtemp(prefix="vs-priv-")) / "helper.sock"
    monkeypatch.setenv("VIBESENSOR_PRIVILEGED_SOCKET", str(socket_path))
    try:
        thread = _serve_once(socket_path, reply)
        assert run_privileged(UPDATE_HELPER, ["nmcli"], timeout_s=5) == expected
        thread.join(timeout=5)
        socket_path.unlink()
        thread = _serve_once(socket_path, reply)
        assert await run_privileged_async(UPDATE_HELPER, ["nmcli"], timeout_s=5) == expected
        thread.join(timeout=5)
    finally:
        shutil.rmtree(socket_path.parent)


@pytest.mark.asyncio
async def test_a_helper_that_never_answers_fails_the_call_at_its_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wedged root-side helper must not hang an update step forever."""
    import vibesensor.common.privileged_helper as client

    # The margin covers systemd starting the helper; it is not what is under test.
    monkeypatch.setattr(client, "_CONNECTION_MARGIN_S", 0.0)
    socket_path = Path(tempfile.mkdtemp(prefix="vs-priv-")) / "helper.sock"
    monkeypatch.setenv("VIBESENSOR_PRIVILEGED_SOCKET", str(socket_path))
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(socket_path))
    server.listen()
    held: list[socket.socket] = []

    def _accept_and_stay_silent() -> None:
        for _ in range(2):
            conn, _addr = server.accept()
            held.append(conn)

    thread = threading.Thread(target=_accept_and_stay_silent, daemon=True)
    thread.start()
    try:
        with pytest.raises(PrivilegedHelperUnavailableError, match="did not answer within 0.2s"):
            run_privileged(UPDATE_HELPER, ["python3", "-c", "pass"], timeout_s=0.2)
        with pytest.raises(PrivilegedHelperUnavailableError, match="did not answer within 0.2s"):
            await run_privileged_async(UPDATE_HELPER, ["python3", "-c", "pass"], timeout_s=0.2)
    finally:
        thread.join(timeout=5)
        for conn in held:
            conn.close()
        server.close()
        shutil.rmtree(socket_path.parent)
