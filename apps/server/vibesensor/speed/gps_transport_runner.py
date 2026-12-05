"""Async GPS transport-running orchestration."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from typing import TYPE_CHECKING

from vibesensor.common.json_types import JsonObject, is_json_object
from vibesensor.speed.gps_transport_lifecycle import TransportLifecycle

if TYPE_CHECKING:
    from vibesensor.speed.gps_transport import GPSTransportState

LOGGER = logging.getLogger(__name__)
_WATCH_ENABLE_PAYLOAD = b'?WATCH={"enable":true,"json":true};\n'
_DEVICES_QUERY_PAYLOAD = b"?DEVICES;\n"
_OUTAGE_SUMMARY_INTERVAL_S = 600.0
"""While GPS stays unavailable, repeat failures log one info summary per interval."""


class _OutageLog:
    """Log GPS outages on state change only, with a periodic summary.

    Without a receiver, gpsd accepts the connection but never sends a fix, so
    every read times out. Logging each retry flooded the journal.
    """

    __slots__ = ("_attempts", "_last_error", "_last_summary_s")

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


async def _close_writer(writer: asyncio.StreamWriter) -> None:
    """Close a gpsd session; one the peer reset re-raises the reset from ``wait_closed``.

    That error was already handled (or the session ended for another reason), so
    it must not end the GPS loop.
    """
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()


class GPSTransportRunner:
    """Own async connect/read/reconnect orchestration for the GPS transport."""

    def __init__(
        self,
        *,
        disabled_poll_s: float,
        reconnect_delay_s: float,
        connect_timeout_s: float,
        read_timeout_s: float,
        reconnect_max_delay_s: float,
    ) -> None:
        self._disabled_poll_s = disabled_poll_s
        self._reconnect_delay_s = reconnect_delay_s
        self._connect_timeout_s = connect_timeout_s
        self._read_timeout_s = read_timeout_s
        self._reconnect_max_delay_s = reconnect_max_delay_s

    async def run(
        self,
        state: GPSTransportState,
        *,
        host: str,
        port: int,
    ) -> None:
        lifecycle = TransportLifecycle(
            initial_delay=self._reconnect_delay_s,
            max_delay=self._reconnect_max_delay_s,
        )
        outage = _OutageLog()
        while True:
            if not state.gps_enabled:
                state.set_enabled(False)
                await asyncio.sleep(self._disabled_poll_s)
                continue

            writer: asyncio.StreamWriter | None = None
            writer_closed = False
            retry_delay: float | None = None
            try:
                state.connection_state = "disconnected"
                reader, connected_writer = await asyncio.wait_for(
                    asyncio.open_connection(host, port),
                    timeout=self._connect_timeout_s,
                )
                writer = connected_writer
                writer.write(_WATCH_ENABLE_PAYLOAD)
                await writer.drain()
                transition = lifecycle.on_connected()
                state._apply_transition_changes(transition.changes)
                retry_delay = await self._read_session(state, reader, writer, lifecycle, outage)
            except asyncio.CancelledError:
                if writer is not None:
                    writer_closed = True
                    await _close_writer(writer)
                state.speed_mps = None
                raise
            except (
                OSError,
                TimeoutError,
                ConnectionError,
                EOFError,
                json.JSONDecodeError,
            ) as exc:
                transition = lifecycle.on_connection_error(exc)
                state._apply_transition_changes(transition.changes)
                delay_s = transition.sleep_before_retry or 0.0
                outage.failed(str(exc) or type(exc).__name__, delay_s)
                LOGGER.debug(
                    "GPS reconnect exception detail",
                    exc_info=True,
                )
                await asyncio.sleep(delay_s)
            finally:
                if writer is not None and not writer_closed:
                    await _close_writer(writer)
            if retry_delay is not None:
                await asyncio.sleep(retry_delay)

    async def _read_session(
        self,
        state: GPSTransportState,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        lifecycle: TransportLifecycle,
        outage: _OutageLog,
    ) -> float | None:
        """Read until disabled or the peer closes; return the delay before reconnecting.

        The reconnect backoff resets only once a TPV report arrives. gpsd without
        a receiver sends nothing after its greeting until one is plugged in, so
        while it has none a quiet read is no failure: the session stays open
        (gpsd announces a hot-plugged receiver on it), and a ``?DEVICES`` query
        checks that gpsd still answers. Reconnecting instead made the receiver
        state flicker between "no receiver" and "no fix" on every retry.
        """
        probe_pending = False
        while True:
            if not state.gps_enabled:
                state.set_enabled(False)
                return None
            try:
                line = await asyncio.wait_for(reader.readline(), timeout=self._read_timeout_s)
            except ValueError as exc:
                # A line past the stream limit (64 KiB): the session is unusable.
                raise ConnectionError("gpsd sent a line longer than the stream limit") from exc
            except TimeoutError:
                if state.device_info is not None or probe_pending:
                    raise
                writer.write(_DEVICES_QUERY_PAYLOAD)
                await writer.drain()
                probe_pending = True
                continue
            probe_pending = False
            if not line:
                transition = lifecycle.on_stream_disconnected()
                state._apply_transition_changes(transition.changes)
                LOGGER.info(
                    "GPS stream closed by gpsd, reconnecting in %gs",
                    transition.sleep_before_retry,
                )
                return transition.sleep_before_retry
            payload = self._decode_json_line(line)
            if payload is None:
                continue
            if state.ingest_message(payload):
                lifecycle.reset_delay()
                outage.recovered()

    @staticmethod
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
