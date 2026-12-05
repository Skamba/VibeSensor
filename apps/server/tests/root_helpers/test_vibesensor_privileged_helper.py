"""Root-side privileged helper: request validation, dispatch, and timeouts."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from test_support.privileged_socket import HELPER_SCRIPT, serve_privileged_helper
from test_support.root_helpers import load_root_helper


def _run_helper(stdin: bytes) -> dict[str, object]:
    completed = subprocess.run(
        [sys.executable, "-I", str(HELPER_SCRIPT)],
        input=stdin,
        capture_output=True,
        check=True,
        timeout=30,
    )
    assert completed.stderr == b""
    return json.loads(completed.stdout)


def test_helpers_name_existing_wrappers_next_to_the_script() -> None:
    module = load_root_helper("vibesensor_privileged_helper.py")

    assert set(module.HELPERS) == {"update", "obd"}
    for wrapper in module.HELPERS.values():
        assert wrapper.parent == HELPER_SCRIPT.parent
        assert wrapper.is_file()


def test_update_request_runs_through_the_allowlist_wrapper() -> None:
    allowed = _run_helper(
        b'{"helper": "update", "args": ["python3", "-c", "pass"], "timeout_s": 10}\n'
    )
    rejected = _run_helper(b'{"helper": "update", "args": ["id"], "timeout_s": 10}\n')

    assert allowed == {"returncode": 0, "stdout": "", "stderr": ""}
    assert rejected["returncode"] == 126
    assert "command 'id' is not allowed" in str(rejected["stderr"])


@pytest.mark.parametrize(
    ("line", "message"),
    [
        (b"", "one JSON line"),
        (b'{"helper": "update", "args": [], "timeout_s": 1}', "one JSON line"),
        (b"[1]\n", "JSON object"),
        (b"{nope\n", "not valid JSON"),
        (b'{"helper": "sh", "args": [], "timeout_s": 1}\n', "unknown helper: 'sh'"),
        (b'{"helper": ["update"], "args": [], "timeout_s": 1}\n', "unknown helper"),
        (b'{"helper": "update", "args": "id", "timeout_s": 1}\n', "list of strings"),
        (b'{"helper": "update", "args": [1], "timeout_s": 1}\n', "list of strings"),
        # A NUL cannot reach exec: refused here, not a crash without a response.
        (b'{"helper": "update", "args": ["a\\u0000b"], "timeout_s": 1}\n', "list of strings"),
        (b'{"helper": "update", "args": [], "timeout_s": 0}\n', "timeout_s"),
        (b'{"helper": "update", "args": [], "timeout_s": 601}\n', "timeout_s"),
        (b'{"helper": "update", "args": [], "timeout_s": true}\n', "timeout_s"),
    ],
)
def test_invalid_requests_are_refused_without_running_anything(line: bytes, message: str) -> None:
    response = _run_helper(line)

    assert response["returncode"] == 2
    assert response["stdout"] == ""
    assert message in str(response["stderr"])


def test_oversized_request_is_refused() -> None:
    padding = "x" * (64 * 1024)
    line = json.dumps({"helper": "update", "args": [padding], "timeout_s": 1}).encode() + b"\n"

    response = _run_helper(line)

    assert response["returncode"] == 2
    assert "64 KiB" in str(response["stderr"])


def test_run_request_enforces_the_timeout_and_keeps_output_tail(tmp_path: Path) -> None:
    module = load_root_helper("vibesensor_privileged_helper.py")
    slow = tmp_path / "slow.sh"
    slow.write_text("#!/bin/sh\necho started\nexec sleep 30\n", encoding="utf-8")
    slow.chmod(0o755)

    response = module.run_request(slow, [], 0.5)

    assert response == {
        "returncode": 124,
        "stdout": "started\n",
        "stderr": "Command timed out after 0.5s",
    }


def test_run_request_keeps_only_the_tail_of_long_output(tmp_path: Path) -> None:
    """The server's client reads at most 2 MiB; each stream is capped at 64 Ki characters."""
    module = load_root_helper("vibesensor_privileged_helper.py")
    chatty = tmp_path / "chatty.sh"
    chatty.write_text(
        "#!/bin/sh\nhead -c 100000 /dev/zero | tr '\\0' o; echo END\n"
        "head -c 100000 /dev/zero | tr '\\0' e >&2; echo END >&2\n",
        encoding="utf-8",
    )
    chatty.chmod(0o755)

    response = module.run_request(chatty, [], 10)

    limit = module.OUTPUT_LIMIT_CHARS
    assert response == {
        "returncode": 0,
        "stdout": "o" * (limit - 4) + "END\n",
        "stderr": "e" * (limit - 4) + "END\n",
    }


def test_run_request_reports_an_unrunnable_wrapper(tmp_path: Path) -> None:
    module = load_root_helper("vibesensor_privileged_helper.py")

    response = module.run_request(tmp_path / "missing.sh", [], 1)

    assert response["returncode"] == 126
    assert "Cannot run missing.sh" in str(response["stderr"])


def _fake_nmcli_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    nmcli = bin_dir / "nmcli"
    nmcli.write_text('#!/bin/sh\necho "nmcli $*"\n', encoding="utf-8")
    nmcli.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("VIBESENSOR_PEER_PID", raising=False)


def _socket_request(socket_path: Path, args: list[str]) -> dict[str, object]:
    request = json.dumps({"helper": "update", "args": args, "timeout_s": 10}).encode() + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(30)
        client.connect(str(socket_path))
        client.sendall(request)
        response = b""
        while not response.endswith(b"\n"):
            chunk = client.recv(65536)
            if not chunk:
                break
            response += chunk
    return json.loads(response)


def test_a_passwd_file_is_accepted_only_from_the_process_that_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The helper tells the wrapper who is on the other end of the socket
    (SO_PEERCRED), so root's nmcli reads only the caller's own descriptor."""
    _fake_nmcli_on_path(tmp_path, monkeypatch)
    up = ["nmcli", "connection", "up", "VibeSensor-Uplink", "passwd-file"]
    own_fd = f"/proc/{os.getpid()}/fd/0"

    with serve_privileged_helper() as socket_path:
        own = _socket_request(socket_path, [*up, own_fd])
        other = _socket_request(socket_path, [*up, "/proc/1/fd/0"])

    assert own == {"returncode": 0, "stdout": f"nmcli {' '.join(up[1:])} {own_fd}\n", "stderr": ""}
    assert other["returncode"] == 126
    assert "is not allowed" in str(other["stderr"])


def test_without_a_socket_caller_no_passwd_file_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_nmcli_on_path(tmp_path, monkeypatch)
    plain = ["nmcli", "connection", "up", "VibeSensor-Uplink"]

    with_file = _run_helper(
        json.dumps(
            {"helper": "update", "args": [*plain, "passwd-file", "/proc/1/fd/0"], "timeout_s": 10}
        ).encode()
        + b"\n"
    )
    without_file = _run_helper(
        json.dumps({"helper": "update", "args": plain, "timeout_s": 10}).encode() + b"\n"
    )

    assert with_file["returncode"] == 126
    assert without_file == {
        "returncode": 0,
        "stdout": f"nmcli {' '.join(plain[1:])}\n",
        "stderr": "",
    }


def test_a_caller_pid_in_the_helpers_own_environment_is_not_passed_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only SO_PEERCRED names the caller: with stdin not a socket there is none,
    even if the helper's environment already holds one."""
    _fake_nmcli_on_path(tmp_path, monkeypatch)
    pid = os.getpid()
    line = json.dumps(
        {
            "helper": "update",
            "args": ["nmcli", "connection", "up", "x", "passwd-file", f"/proc/{pid}/fd/0"],
            "timeout_s": 10,
        }
    ).encode()
    completed = subprocess.run(
        [sys.executable, "-I", str(HELPER_SCRIPT)],
        input=line + b"\n",
        capture_output=True,
        check=True,
        timeout=30,
        env={**os.environ, "VIBESENSOR_PEER_PID": str(pid)},
    )

    response = json.loads(completed.stdout)
    assert response["returncode"] == 126
    assert "is not allowed" in response["stderr"]


def test_peer_pid_is_known_only_for_a_unix_socket() -> None:
    module = load_root_helper("vibesensor_privileged_helper.py")
    read_end, write_end = os.pipe()
    left, right = socket.socketpair(socket.AF_UNIX)
    with left, right:
        unix_pid = module.peer_pid(left.fileno())
    with socket.create_server(("127.0.0.1", 0)) as server:
        with socket.create_connection(server.getsockname()) as client:
            tcp_pid = module.peer_pid(client.fileno())
    try:
        pipe_pid = module.peer_pid(read_end)
    finally:
        os.close(read_end)
        os.close(write_end)

    assert unix_pid == os.getpid()
    assert tcp_pid is None
    assert pipe_pid is None
