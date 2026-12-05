"""`Elm327Session` against a scripted ELM adapter on a real socket pair.

The session's own socket is one end of a `socket.socketpair()`, so timeouts,
partial reads and a closed peer behave as the kernel makes them. The adapter
end answers each command the moment the session sends it.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace

import pytest

from vibesensor.speed.obd import elm327
from vibesensor.speed.obd.elm327 import Elm327Session, ObdTransportError

_Reply = Callable[[str], bytes | None]


class _AdapterLink:
    """The session's socket: a socket-pair end whose peer is a scripted adapter."""

    def __init__(self, reply: _Reply, *, recv_chunk: int = 512) -> None:
        self._sock, self.adapter = socket.socketpair()
        self._reply = reply
        self._recv_chunk = recv_chunk
        self.connected_to: tuple[str, int] | None = None
        self.commands: list[str] = []
        self.closed = False

    # -- what Elm327Session calls ------------------------------------------
    def connect(self, address: tuple[str, int]) -> None:
        self.connected_to = address

    def settimeout(self, value: float | None) -> None:
        self._sock.settimeout(value)

    def gettimeout(self) -> float | None:
        return self._sock.gettimeout()

    def recv(self, bufsize: int) -> bytes:
        # A Bluetooth serial link delivers a response in pieces.
        return self._sock.recv(min(bufsize, self._recv_chunk))

    def sendall(self, payload: bytes) -> None:
        self._sock.sendall(payload)
        command = self.adapter.recv(512).decode("ascii")
        assert command.endswith("\r"), f"command not terminated: {command!r}"
        self.commands.append(command[:-1])
        answer = self._reply(command[:-1])
        if answer is not None:
            self.adapter.sendall(answer)

    def close(self) -> None:
        self.closed = True
        self._sock.close()

    def shutdown(self) -> None:
        self._sock.close()
        self.adapter.close()


@pytest.fixture
def link_factory(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., _AdapterLink]]:
    links: list[_AdapterLink] = []
    requested: list[tuple[int, int, int]] = []

    def _make(reply: _Reply, **kwargs: int) -> _AdapterLink:
        link = _AdapterLink(reply, **kwargs)
        links.append(link)

        def _socket(family: int, kind: int, proto: int) -> _AdapterLink:
            requested.append((family, kind, proto))
            return link

        # Only the module under test gets the scripted socket.
        monkeypatch.setattr(
            elm327,
            "socket",
            SimpleNamespace(socket=_socket, SOCK_STREAM=socket.SOCK_STREAM),
        )
        return link

    yield _make
    for link in links:
        link.shutdown()
    assert all(kind == socket.SOCK_STREAM for _family, kind, _proto in requested)


def _ok(_command: str) -> bytes:
    return b"OK\r\r>"


def _connected(link: _AdapterLink, *, read_timeout_s: float = 0.2) -> Elm327Session:
    session = Elm327Session(read_timeout_s=read_timeout_s)
    session.connect("aabbccddeeff", 1)
    return session


def test_connect_dials_the_colon_separated_mac_and_discards_the_adapter_banner(
    link_factory: Callable[..., _AdapterLink],
) -> None:
    link = link_factory(lambda _command: b"410D28\r\r>")
    link.adapter.sendall(b"ELM327 v1.5\r\r>")

    session = _connected(link)

    assert link.connected_to == ("AA:BB:CC:DD:EE:FF", 1)
    # The banner the adapter sent on connect is not taken for the answer.
    assert session.request("010D") == "410D28"


def test_connect_failure_closes_the_socket_and_raises_a_transport_error(
    link_factory: Callable[..., _AdapterLink],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    link = link_factory(_ok)

    def _refuse(_address: tuple[str, int]) -> None:
        raise ConnectionRefusedError("Connection refused")

    monkeypatch.setattr(link, "connect", _refuse)
    session = Elm327Session(read_timeout_s=0.2)

    with pytest.raises(ObdTransportError, match="RFCOMM connect failed: Connection refused"):
        session.connect("aabbccddeeff", 1)

    assert link.closed
    with pytest.raises(ObdTransportError, match="not connected"):
        session.request("010D")


def test_an_adapter_that_drops_the_link_right_after_connecting_leaves_no_socket_open(
    link_factory: Callable[..., _AdapterLink],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The connect loop retries every few seconds; each failed try must free its socket."""
    link = link_factory(_ok)

    def _reset(_bufsize: int) -> bytes:
        raise ConnectionResetError("Connection reset by peer")

    monkeypatch.setattr(link, "recv", _reset)
    session = Elm327Session(read_timeout_s=0.2)

    with pytest.raises(ObdTransportError, match="Connection reset by peer"):
        session.connect("aabbccddeeff", 1)

    assert link.closed
    with pytest.raises(ObdTransportError, match="not connected"):
        session.request("010D")


def test_initialize_resets_the_adapter_then_sets_the_protocol_options_in_order(
    link_factory: Callable[..., _AdapterLink],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    link = link_factory(lambda command: b"\r\rELM327 v1.5\r\r>" if command == "ATZ" else b"OK\r\r>")
    session = _connected(link)
    pauses: list[float] = []
    monkeypatch.setattr(
        elm327,
        "time",
        SimpleNamespace(sleep=pauses.append, monotonic=time.monotonic),
    )

    session.initialize()

    assert link.commands == ["ATZ", "ATE0", "ATL0", "ATS0", "ATH0", "ATSP0", "ATAT2"]
    assert pauses == [0.4]


def test_request_upper_cases_the_command_and_strips_echo_and_prompt(
    link_factory: Callable[..., _AdapterLink],
) -> None:
    link = link_factory(lambda _command: b"010D\r41 0D 28\r\r>")
    session = _connected(link)

    assert session.request(" 010d ") == "41 0D 28"
    assert link.commands == ["010D"]


@pytest.mark.parametrize("recv_chunk", [1, 3, 7])
def test_request_reads_until_the_prompt_however_the_response_is_split(
    link_factory: Callable[..., _AdapterLink],
    recv_chunk: int,
) -> None:
    link = link_factory(lambda _command: b"SEARCHING...\r41 0C 1A F8\r\r>", recv_chunk=recv_chunk)
    session = _connected(link)

    response = session.request("010C")

    assert response == "SEARCHING...\n41 0C 1A F8"
    assert elm327.parse_pid_010c_rpm(response) == pytest.approx(0x1AF8 / 4.0)


def test_request_ignores_bytes_left_over_from_an_earlier_exchange(
    link_factory: Callable[..., _AdapterLink],
) -> None:
    link = link_factory(lambda _command: b"410D32\r\r>")
    session = _connected(link)
    link.adapter.sendall(b"410D99\r\r>")  # a late answer to an abandoned request

    assert session.request("010D") == "410D32"


def test_silent_adapter_times_out_and_the_session_keeps_its_read_timeout(
    link_factory: Callable[..., _AdapterLink],
) -> None:
    answers: list[bytes | None] = [None, b"410D28\r\r>"]
    link = link_factory(lambda _command: answers.pop(0))
    session = _connected(link, read_timeout_s=0.2)

    with pytest.raises(ObdTransportError, match="Timed out waiting for OBD response prompt"):
        session.request("010D", timeout_s=0.05)

    assert link.gettimeout() == pytest.approx(0.2)
    # The session is still usable once the adapter answers again.
    assert session.request("010D") == "410D28"


def test_response_without_a_prompt_times_out(
    link_factory: Callable[..., _AdapterLink],
) -> None:
    link = link_factory(lambda _command: b"410D28\r\r")
    session = _connected(link)

    with pytest.raises(ObdTransportError, match="Timed out waiting for OBD response prompt"):
        session.request("010D", timeout_s=0.05)


def test_an_adapter_that_keeps_talking_without_a_prompt_fails_when_the_request_time_is_up(
    link_factory: Callable[..., _AdapterLink],
) -> None:
    """The request timeout bounds the whole exchange, not each read."""
    link = link_factory(lambda _command: None)
    session = _connected(link)
    stop = threading.Event()

    def _chatter() -> None:
        # A paired GPS receiver: one NMEA line well inside every read timeout.
        while not stop.wait(0.05):
            link.adapter.sendall(b"$GPRMC,123519,A,4807.038,N,01131.000,E*6A\r\n")
        link.adapter.close()

    chatter = threading.Thread(target=_chatter)
    stop_after = threading.Timer(3.0, stop.set)
    chatter.start()
    stop_after.start()
    started = time.monotonic()
    try:
        with pytest.raises(ObdTransportError, match="Timed out waiting for OBD response prompt"):
            session.request("010D", timeout_s=0.3)
        elapsed_s = time.monotonic() - started
    finally:
        stop_after.cancel()
        stop.set()
        chatter.join()

    assert elapsed_s < 1.5


def test_an_adapter_flooding_bytes_without_a_prompt_is_cut_off(
    link_factory: Callable[..., _AdapterLink],
) -> None:
    link = link_factory(lambda _command: b"41 0D 28 " * 1000)
    session = _connected(link)

    with pytest.raises(ObdTransportError, match="without a response prompt"):
        session.request("010D", timeout_s=2.0)


def test_adapter_dropping_the_link_mid_response_is_a_transport_error(
    link_factory: Callable[..., _AdapterLink],
) -> None:
    link = link_factory(lambda _command: b"410D")
    session = _connected(link)

    def _answer_then_drop(_command: str) -> bytes | None:
        link.adapter.sendall(b"410D")
        link.adapter.close()
        return None

    link._reply = _answer_then_drop

    with pytest.raises(ObdTransportError, match="closed the RFCOMM socket"):
        session.request("010D")


def test_close_is_idempotent_and_a_closed_session_refuses_requests(
    link_factory: Callable[..., _AdapterLink],
) -> None:
    link = link_factory(_ok)
    session = _connected(link)

    session.close()
    session.close()

    assert link.closed
    with pytest.raises(ObdTransportError, match="not connected"):
        session.request("010D")
