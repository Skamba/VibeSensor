"""``GPSSpeedMonitor.run()`` against a scripted gpsd: reading, probing and reconnecting."""

from __future__ import annotations

import asyncio
import json
import socket
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress

import pytest
from test_support.polling import async_wait_until

from vibesensor.speed import gpsd_client
from vibesensor.speed.gps_speed import GPSSpeedMonitor

type _Session = Callable[[asyncio.StreamReader, asyncio.StreamWriter, int], Awaitable[None]]
"""What the fake gpsd does with one connection, given its number (from 1)."""

# Read timeout for tests whose fake gpsd answers every probe: an unanswered probe
# reconnects, so it must outlast a busy runner's scheduling delays.
_ANSWERED_READ_TIMEOUT_S = 0.25


def _tpv(speed: object, *, mode: int = 3) -> bytes:
    payload = {"class": "TPV", "device": "/dev/ttyACM0", "mode": mode, "speed": speed}
    return json.dumps(payload).encode() + b"\n"


@asynccontextmanager
async def _monitor_reading(
    session: _Session,
) -> AsyncIterator[tuple[GPSSpeedMonitor, asyncio.Task[None]]]:
    """A running monitor connected to a gpsd that treats each connection with *session*."""
    monitor = GPSSpeedMonitor(gps_enabled=True)
    handlers: set[asyncio.Task[None]] = set()
    connections = 0

    async def _serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal connections
        connections += 1
        handlers.add(asyncio.current_task())  # type: ignore[arg-type]
        try:
            with suppress(ConnectionError):
                await reader.readline()  # ?WATCH
                await session(reader, writer, connections)
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    server = await asyncio.start_server(_serve, host="127.0.0.1", port=0)
    host, port = server.sockets[0].getsockname()[:2]
    task = asyncio.create_task(monitor.run(host=host, port=port))
    try:
        yield monitor, task
    finally:
        task.cancel()
        server.close()
        for handler in handlers:
            handler.cancel()
        await asyncio.gather(task, *handlers, return_exceptions=True)
        await server.wait_closed()


@pytest.mark.asyncio
async def test_lines_that_are_no_json_object_are_skipped() -> None:
    async def _session(reader, writer, _number) -> None:
        writer.writelines(
            [
                b'{"class":"VERSION","release":"3.25"}\n',
                b"NOT VALID JSON\n",
                b'["array"]\n',
                b"42\n",
                b"null\n",
                _tpv(9.5),
            ]
        )
        await reader.read()

    async with _monitor_reading(_session) as (monitor, _task):
        assert await async_wait_until(lambda: monitor.speed_mps == 9.5, timeout_s=5.0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected_delays"),
    [
        pytest.param(TimeoutError(), [2.0, 4.0, 8.0, 15.0], id="timeout-doubles-and-caps"),
        # Nothing listens yet: gpsd is picked up within the initial delay once it is back.
        pytest.param(ConnectionRefusedError("refused"), [2.0] * 4, id="refused-keeps-retrying"),
    ],
)
async def test_failed_connects_are_retried_and_logged_once(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: OSError,
    expected_delays: list[float],
) -> None:
    monitor = GPSSpeedMonitor(gps_enabled=True)
    delays: list[float] = []

    async def _failing_open(_host: str, _port: int) -> None:
        raise error

    async def _record_sleep(delay_s: float) -> None:
        delays.append(delay_s)
        assert monitor.state.connection_state == "disconnected"
        assert monitor.state.last_error == (str(error) or "TimeoutError")
        assert monitor.state.reconnect_delay_s == delay_s
        if len(delays) == 4:
            raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "open_connection", _failing_open)
    monkeypatch.setattr(asyncio, "sleep", _record_sleep)
    with pytest.raises(asyncio.CancelledError):
        await monitor.run(port=2947)

    assert delays == expected_delays
    warnings = [record for record in caplog.records if record.levelname == "WARNING"]
    assert len(warnings) == 1
    assert warnings[0].exc_info is None


@pytest.mark.asyncio
async def test_a_closed_stream_clears_the_speed_and_waits_before_reconnecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A gpsd that accepts and closes at once must not cause a tight reconnect loop."""
    disconnect = asyncio.Event()
    delays: list[float] = []

    async def _session(_reader, writer, _number) -> None:
        writer.write(_tpv(42.0))
        await writer.drain()
        await disconnect.wait()

    async with _monitor_reading(_session) as (monitor, _task):
        assert await async_wait_until(lambda: monitor.speed_mps == 42.0, timeout_s=5.0)
        original_sleep = asyncio.sleep

        async def _hold(delay_s: float) -> None:
            if delay_s == gpsd_client.RECONNECT_DELAY_S:
                delays.append(delay_s)
                await asyncio.Event().wait()
            await original_sleep(delay_s)

        monkeypatch.setattr(asyncio, "sleep", _hold)
        disconnect.set()
        assert await async_wait_until(lambda: bool(delays), timeout_s=5.0)
        assert monitor.speed_mps is None
        assert monitor.state.connection_state == "disconnected"
        assert monitor.state.last_error is None


@pytest.mark.asyncio
async def test_a_disabled_monitor_never_connects(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _no_connection(*_args: object) -> None:
        raise AssertionError("must not connect")

    monkeypatch.setattr(asyncio, "open_connection", _no_connection)
    # The supervisor restarts a task that returns, so run() must keep waiting.
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(GPSSpeedMonitor(gps_enabled=False).run(port=2947), timeout=0.05)


@pytest.mark.asyncio
async def test_programming_errors_end_the_task(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _session(reader, writer, _number) -> None:
        writer.write(_tpv(12.3))
        await reader.read()

    async with _monitor_reading(_session) as (monitor, task):

        def _bug(_payload: object) -> bool:
            raise RuntimeError("bug")

        monkeypatch.setattr(monitor, "handle_message", _bug)
        with pytest.raises(RuntimeError, match="bug"):
            await asyncio.wait_for(task, timeout=5.0)


@pytest.mark.asyncio
async def test_cancelling_closes_the_connection() -> None:
    connection_ended = asyncio.Event()

    async def _session(reader, writer, _number) -> None:
        writer.write(_tpv(10.0))
        await reader.read()
        connection_ended.set()

    async with _monitor_reading(_session) as (monitor, task):
        assert await async_wait_until(lambda: monitor.speed_mps == 10.0, timeout_s=5.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(connection_ended.wait(), timeout=5.0)


async def _send_oversized_line(writer: asyncio.StreamWriter) -> None:
    writer.write(b'{"class":"SKY","satellites":[' + b" " * 70_000 + b"]}\n")
    await writer.drain()


async def _reset_connection(writer: asyncio.StreamWriter) -> None:
    # Linger 0: close sends a reset instead of a clean end of stream.
    sock = writer.get_extra_info("socket")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    writer.transport.abort()


@pytest.mark.asyncio
@pytest.mark.parametrize("break_session", [_send_oversized_line, _reset_connection])
async def test_a_broken_session_reconnects_instead_of_ending_gps(
    monkeypatch: pytest.MonkeyPatch,
    break_session: Callable[[asyncio.StreamWriter], Awaitable[None]],
) -> None:
    """A line past the stream limit (64 KiB), or a gpsd killed with our ``?WATCH`` unread."""
    monkeypatch.setattr(gpsd_client, "RECONNECT_DELAY_S", 0.01)
    sessions = 0

    async def _session(reader, writer, number) -> None:
        nonlocal sessions
        sessions = number
        if number == 1:
            await break_session(writer)
        else:
            writer.write(_tpv(17.5))
        await reader.read()

    async with _monitor_reading(_session) as (monitor, task):
        assert await async_wait_until(
            lambda: monitor.speed_mps == 17.5 or task.done(), timeout_s=5.0
        )
        assert not task.done(), task.exception()
        assert sessions == 2


@pytest.mark.asyncio
async def test_gpsd_without_receiver_keeps_the_session_for_a_hot_plugged_one(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """No receiver: probe instead of reconnecting; a hot-plugged one reuses the session."""
    monkeypatch.setattr(gpsd_client, "READ_TIMEOUT_S", _ANSWERED_READ_TIMEOUT_S)
    queries: list[bytes] = []
    sessions = 0

    async def _session(reader, writer, number) -> None:
        nonlocal sessions
        sessions = number
        writer.write(b'{"class":"VERSION","rev":"3.25"}\n{"class":"DEVICES","devices":[]}\n')
        while len(queries) < 3:
            queries.append(await reader.readline())
            writer.write(b'{"class":"DEVICES","devices":[]}\n')
        assert monitor.state.connection_state == "connected"
        assert monitor.state.device is None
        writer.write(b'{"class":"DEVICE","path":"/dev/ttyACM0","activated":"2026-10-06T10:00Z"}\n')
        writer.write(_tpv(10.0))
        await reader.read()

    async with _monitor_reading(_session) as (monitor, _task):
        assert await async_wait_until(lambda: monitor.speed_mps == 10.0, timeout_s=10.0)

    assert set(queries) == {b"?DEVICES;\n"}
    assert sessions == 1
    assert not [record for record in caplog.records if record.levelname == "WARNING"]


@pytest.mark.asyncio
async def test_gpsd_that_stops_answering_is_reconnected_with_backoff(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """gpsd never answers, not even ``?DEVICES``: back off, warn once, log the recovery."""
    monkeypatch.setattr(gpsd_client, "RECONNECT_DELAY_S", 0.01)
    monkeypatch.setattr(gpsd_client, "RECONNECT_MAX_DELAY_S", 0.04)
    monkeypatch.setattr(gpsd_client, "READ_TIMEOUT_S", 0.02)
    sessions = 0
    answering = asyncio.Event()

    async def _session(reader, writer, number) -> None:
        nonlocal sessions
        sessions = number
        if answering.is_set():
            writer.write(_tpv(10.0))
        await reader.read()

    caplog.set_level("DEBUG", logger=gpsd_client.__name__)
    async with _monitor_reading(_session) as (monitor, _task):
        # Successful connects alone do not reset the backoff.
        assert await async_wait_until(lambda: sessions >= 5, timeout_s=5.0)
        assert await async_wait_until(
            lambda: monitor.state.reconnect_delay_s == 0.04, timeout_s=5.0
        )
        answering.set()
        assert await async_wait_until(lambda: monitor.speed_mps == 10.0, timeout_s=5.0)

    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert [message.split(";")[0] for message in warnings] == ["GPS unavailable (TimeoutError)"]
    assert any(r.getMessage().startswith("GPS data resumed after") for r in caplog.records)
