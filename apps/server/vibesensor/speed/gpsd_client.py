"""The connection to gpsd: connect, read its messages, and reconnect with backoff."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from typing import TYPE_CHECKING

from vibesensor.common.json_types import JsonObject, is_json_object

if TYPE_CHECKING:
    from vibesensor.speed.gps_speed import GPSSpeedMonitor

__all__ = ["GpsdClient"]

LOGGER = logging.getLogger(__name__)

CONNECT_TIMEOUT_S = 3.0
READ_TIMEOUT_S = 3.0
RECONNECT_DELAY_S = 2.0
"""Delay before the first reconnect; it doubles while gpsd stays silent."""
RECONNECT_MAX_DELAY_S = 15.0

_WATCH_ENABLE_PAYLOAD = b'?WATCH={"enable":true,"json":true};\n'
_DEVICES_QUERY_PAYLOAD = b"?DEVICES;\n"
_OUTAGE_SUMMARY_INTERVAL_S = 600.0
"""While GPS stays unavailable, repeat failures log one info summary per interval."""


class GpsdClient:
    """Feed gpsd's messages to a ``GPSSpeedMonitor`` for as long as the server runs."""

    def __init__(self, monitor: GPSSpeedMonitor, *, host: str, port: int) -> None:
        self._monitor = monitor
        self._host = host
        self._port = port
        self._backoff_s = RECONNECT_DELAY_S
        self._outage = _OutageLog()

    async def run(self) -> None:
        while True:
            error: str | None = None
            try:
                await self._run_session()
            except OSError as exc:  # includes timeouts and connection errors
                error = str(exc) or type(exc).__name__
                delay_s = self._delay_after(exc)
                self._outage.failed(error, delay_s)
                LOGGER.debug("GPS reconnect exception detail", exc_info=True)
            else:
                # gpsd closed the stream. Wait here too, so a peer that accepts and
                # closes at once cannot cause a tight loop.
                delay_s = self._backoff_s = RECONNECT_DELAY_S
                LOGGER.info("GPS stream closed by gpsd, reconnecting in %gs", delay_s)
            self._monitor.mark_disconnected(error=error, reconnect_delay_s=delay_s)
            await asyncio.sleep(delay_s)

    def _delay_after(self, exc: OSError) -> float:
        """The delay before the next try; doubles unless the connection was refused.

        A refusal means nothing listens (gpsd stopped or not started yet). Trying
        again costs nothing, and backing off would leave the speed missing long
        after gpsd is back.
        """
        if isinstance(exc, ConnectionRefusedError):
            return RECONNECT_DELAY_S
        delay_s = self._backoff_s
        self._backoff_s = min(RECONNECT_MAX_DELAY_S, delay_s * 2.0)
        return delay_s

    async def _run_session(self) -> None:
        """Connect and read until gpsd closes the stream."""
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self._host, self._port), timeout=CONNECT_TIMEOUT_S
        )
        try:
            writer.write(_WATCH_ENABLE_PAYLOAD)
            await writer.drain()
            self._monitor.mark_connected()
            await self._read(reader, writer)
        finally:
            writer.close()
            # A session the peer reset raises that reset again here. It was already
            # handled, so it must not end the GPS task.
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    async def _read(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Read messages until gpsd closes the stream.

        The backoff resets only once a TPV report arrives: gpsd accepts
        connections without a receiver, and then sends nothing after its greeting
        until one is plugged in. So while it has none a quiet read is no failure:
        the session stays open (gpsd announces a hot-plugged receiver on it), and a
        ``?DEVICES`` query checks that gpsd still answers.
        """
        query_unanswered = False
        while True:
            try:
                line = await asyncio.wait_for(reader.readline(), timeout=READ_TIMEOUT_S)
            except ValueError as exc:
                # A line past the stream limit (64 KiB): the session is unusable.
                raise ConnectionError("gpsd sent a line longer than the stream limit") from exc
            except TimeoutError:
                if self._monitor.state.device is not None or query_unanswered:
                    raise
                writer.write(_DEVICES_QUERY_PAYLOAD)
                await writer.drain()
                query_unanswered = True
                continue
            if not line:
                return
            query_unanswered = False
            payload = _decode_json_line(line)
            if payload is not None and self._monitor.handle_message(payload):
                self._backoff_s = RECONNECT_DELAY_S
                self._outage.recovered()


def _decode_json_line(line: bytes) -> JsonObject | None:
    try:
        parsed = json.loads(line.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        LOGGER.debug("Ignoring malformed GPS JSON line")
        return None
    if not is_json_object(parsed):
        LOGGER.debug("Ignoring non-object GPS JSON line")
        return None
    return parsed


class _OutageLog:
    """Log GPS outages on state change only, with a periodic summary.

    A gpsd that stays silent fails every retry; logging each one flooded the journal.
    """

    def __init__(self) -> None:
        self._attempts = 0
        self._last_error: str | None = None
        self._last_summary_s = 0.0

    def failed(self, error: str, retry_in_s: float) -> None:
        self._attempts += 1
        now = time.monotonic()
        if error != self._last_error:
            self._last_error = error
            self._last_summary_s = now
            LOGGER.warning(
                "GPS unavailable (%s); retrying with backoff, further failures are logged "
                "every %.0f min",
                error,
                _OUTAGE_SUMMARY_INTERVAL_S / 60,
            )
        elif now - self._last_summary_s >= _OUTAGE_SUMMARY_INTERVAL_S:
            self._last_summary_s = now
            LOGGER.info(
                "GPS still unavailable after %d attempts (%s); next retry in %gs",
                self._attempts,
                error,
                retry_in_s,
            )
        else:
            LOGGER.debug("GPS retry %d failed (%s); next in %gs", self._attempts, error, retry_in_s)

    def recovered(self) -> None:
        if self._last_error is not None:
            LOGGER.info("GPS data resumed after %d failed attempts", self._attempts)
        self._attempts = 0
        self._last_error = None
