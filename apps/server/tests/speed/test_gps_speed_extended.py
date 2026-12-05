from __future__ import annotations

import asyncio

import pytest
from test_support.polling import async_wait_until

from vibesensor.speed.gps_speed import GPSSpeedMonitor

_TPV_10_MPS = b'{"class":"TPV","device":"/dev/ttyACM0","mode":3,"speed":10.0}\n'


@pytest.mark.asyncio
async def test_run_can_be_cancelled_while_gps_stream_hangs() -> None:
    monitor = GPSSpeedMonitor(gps_enabled=True)
    client_connected = asyncio.Event()

    async def _handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client_connected.set()
        try:
            # One fix, then the stream hangs.
            writer.write(_TPV_10_MPS)
            await writer.drain()
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(_handler, host="127.0.0.1", port=0)
    host, port = server.sockets[0].getsockname()[:2]
    task = asyncio.create_task(monitor.run(host=host, port=port))
    try:
        await asyncio.wait_for(client_connected.wait(), timeout=1.0)
        assert await async_wait_until(lambda: monitor.speed_mps == 10.0, timeout_s=5.0)
        task.cancel()
        results = await asyncio.gather(task, return_exceptions=True)
        assert isinstance(results[0], asyncio.CancelledError)
        # A stopped monitor reports no speed, not its last fix.
        assert monitor.speed_mps is None
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_run_cancellation_waits_writer_close_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = GPSSpeedMonitor(gps_enabled=True)
    read_started = asyncio.Event()
    release_read = asyncio.Event()

    class _FakeReader:
        def __init__(self) -> None:
            self.lines = [_TPV_10_MPS]

        async def readline(self) -> bytes:
            if self.lines:
                return self.lines.pop(0)
            read_started.set()
            await release_read.wait()
            return b""

    class _FakeWriter:
        def __init__(self) -> None:
            self.wait_closed_calls = 0

        def write(self, _payload: bytes) -> None:
            return None

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            return None

        async def wait_closed(self) -> None:
            self.wait_closed_calls += 1

    fake_writer = _FakeWriter()

    async def _open_connection(_host: str, _port: int):
        return _FakeReader(), fake_writer

    monkeypatch.setattr(asyncio, "open_connection", _open_connection)
    task = asyncio.create_task(monitor.run(host="127.0.0.1", port=2947))
    try:
        await asyncio.wait_for(read_started.wait(), timeout=1.0)
        assert monitor.speed_mps == 10.0
        task.cancel()
        results = await asyncio.gather(task, return_exceptions=True)
        assert isinstance(results[0], asyncio.CancelledError)
        assert fake_writer.wait_closed_calls == 1
        assert monitor.speed_mps is None
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
