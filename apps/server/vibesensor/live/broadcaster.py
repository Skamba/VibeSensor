"""Live WebSocket broadcaster.

One task per app builds the live payload at the UI push rate and sends it to
every connected browser. Spectra ("heavy" data) are included on a subset of
ticks. A socket whose send fails or exceeds the send timeout is dropped and its
``on_drop`` callback ends the owning ``/ws`` endpoint, which closes it; the
browser reconnects on its own. This send-side check is also how half-open
(zombie) connections are found, so a silent passive viewer is never dropped.

The ``/ws`` route calls ``add``/``remove``/``select`` on the event loop, so they
can land while a tick awaits serialization. A tick therefore works from a
snapshot of the connections and their selections taken when it starts; changes
take effect on the next tick.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import anyio
from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect, WebSocketDisconnected

from vibesensor.common.failure_utils import bounded_failure_message
from vibesensor.common.json_utils import json_text_dumps, sanitize_for_json
from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
from vibesensor.live.payload_types import LiveWsPayload, WsErrorPayload

if TYPE_CHECKING:
    from vibesensor.live.ws_payload_projection import LiveWsPayloadProjector

__all__ = [
    "ERROR_PAYLOAD_TEXT",
    "UI_HEAVY_PUSH_HZ",
    "UI_PUSH_HZ",
    "BroadcastTickLoopFailure",
    "LiveBroadcaster",
]

LOGGER = logging.getLogger(__name__)

UI_PUSH_HZ: Final[int] = 10
"""How often the live payload is sent to the browsers (Hz)."""

UI_HEAVY_PUSH_HZ: Final[int] = 4
"""How often it includes the spectra (Hz)."""

SEND_TIMEOUT_S = 0.5
"""Per-connection send timeout; slower connections are dropped."""

_SEND_ERROR_LOG_INTERVAL_S = 10.0
_MAX_CONSECUTIVE_TICK_FAILURES = 10
_CLIENT_GONE_EXCEPTIONS = (OSError, TimeoutError, WebSocketDisconnect, WebSocketDisconnected)
"""Send failures that just mean the browser went away or stalled."""
_BUILD_FAILURE_EXCEPTIONS = (
    TypeError,
    ValueError,
    OverflowError,
    KeyError,
    AttributeError,
    RuntimeError,
)
_ERROR_PAYLOAD: WsErrorPayload = {"error": "payload_build_failed"}
ERROR_PAYLOAD_TEXT = json_text_dumps(_ERROR_PAYLOAD)


class BroadcastTickLoopFailure(RuntimeError):
    """Repeated broadcast-loop failure escalated to outer runtime supervision."""

    def __init__(self, *, consecutive_failures: int, cause: Exception) -> None:
        self.consecutive_failures = consecutive_failures
        self.cause = cause
        super().__init__(
            "WebSocket broadcast tick failed "
            f"{consecutive_failures} consecutive times: {bounded_failure_message(cause)}"
        )


@dataclass(eq=False, slots=True)
class _Connection:
    websocket: WebSocket
    selected_sensor_id: str | None
    on_drop: Callable[[], None]


class LiveBroadcaster:
    """Track connected browsers and push the live payload to them at a fixed rate."""

    def __init__(
        self,
        *,
        payload_source: LiveWsPayloadProjector,
        ingest_diagnostics: IngestDiagnosticsCollector,
        push_hz: int,
        heavy_push_hz: int,
    ) -> None:
        self._payload_source = payload_source
        self._ingest_diagnostics = ingest_diagnostics
        self._push_hz = max(1, push_hz)
        self._heavy_push_hz = max(1, heavy_push_hz)
        self._heavy_credit = 0
        self._connections: dict[int, _Connection] = {}
        self._last_send_error_log_s = float("-inf")

    # -- connections (called from the /ws route on the event loop) ------------

    def add(
        self,
        websocket: WebSocket,
        selected_sensor_id: str | None,
        *,
        on_drop: Callable[[], None],
    ) -> None:
        """Register *websocket*; ``on_drop`` runs if a send to it fails."""
        self._connections[id(websocket)] = _Connection(websocket, selected_sensor_id, on_drop)

    def remove(self, websocket: WebSocket) -> None:
        self._connections.pop(id(websocket), None)

    def select(self, websocket: WebSocket, sensor_id: str | None) -> None:
        """Change which sensor *websocket* has selected."""
        conn = self._connections.get(id(websocket))
        if conn is not None:
            conn.selected_sensor_id = sensor_id

    def connection_count(self) -> int:
        return len(self._connections)

    # -- broadcasting ----------------------------------------------------------

    def _next_tick_includes_heavy(self) -> bool:
        """Spread heavy ticks evenly: ``heavy_push_hz`` of every ``push_hz`` ticks."""
        if self._heavy_push_hz >= self._push_hz:
            return True
        self._heavy_credit += self._heavy_push_hz
        if self._heavy_credit < self._push_hz:
            return False
        self._heavy_credit -= self._push_hz
        return True

    async def broadcast(self, *, include_heavy: bool) -> None:
        """Build the payload once and send it to every connection open at tick start."""
        targets = [(conn, conn.selected_sensor_id) for conn in self._connections.values()]
        if not targets:
            return
        try:
            shared: LiveWsPayload | None = self._payload_source.build_shared_payload(
                include_heavy=include_heavy,
            )
        except _BUILD_FAILURE_EXCEPTIONS:
            LOGGER.error(
                "WebSocket payload build failed; sending error payload to %d connection(s).",
                len(targets),
                exc_info=True,
            )
            shared = None

        texts: dict[str | None, str] = {}
        for _conn, selected in targets:
            if selected not in texts:
                texts[selected] = (
                    ERROR_PAYLOAD_TEXT
                    if shared is None
                    else await anyio.to_thread.run_sync(_serialize, shared, selected)
                )
        async with anyio.create_task_group() as task_group:
            for conn, selected in targets:
                task_group.start_soon(self._send, conn, texts[selected])

    async def _send(self, conn: _Connection, text: str) -> None:
        """Send to one connection; any failure drops only that connection."""
        if self._connections.get(id(conn.websocket)) is not conn:
            return  # removed while this tick serialized; its /ws endpoint closes it
        try:
            with anyio.fail_after(SEND_TIMEOUT_S):
                await conn.websocket.send_text(text)
        except Exception as exc:  # one bad socket must never fail the tick for every viewer
            self._log_send_failure(conn, exc)
            if self._connections.get(id(conn.websocket)) is conn:
                del self._connections[id(conn.websocket)]
            conn.on_drop()

    def _log_send_failure(self, conn: _Connection, exc: BaseException) -> None:
        now = anyio.current_time()
        if now - self._last_send_error_log_s < _SEND_ERROR_LOG_INTERVAL_S:
            return
        self._last_send_error_log_s = now
        if isinstance(exc, _CLIENT_GONE_EXCEPTIONS):
            LOGGER.info(
                "WebSocket client gone (selected_sensor=%r, %s); dropping connection.",
                conn.selected_sensor_id,
                type(exc).__name__,
            )
            return
        LOGGER.warning(
            "WebSocket send failed (selected_sensor=%r); dropping connection.",
            conn.selected_sensor_id,
            exc_info=exc,
        )

    async def run(self) -> None:
        """Broadcast at ``push_hz`` until cancelled.

        A failed tick is logged and the next tick runs as usual, so one bad tick
        costs one frame, not the live view. Only ``_MAX_CONSECUTIVE_TICK_FAILURES``
        failed ticks in a row escalate as :class:`BroadcastTickLoopFailure`, so the
        task supervisor owns restart/backoff and health reporting.
        """
        interval_s = 1.0 / self._push_hz
        consecutive_failures = 0
        while True:
            tick_start = anyio.current_time()
            include_heavy = self._next_tick_includes_heavy()
            try:
                await self.broadcast(include_heavy=include_heavy)
            except Exception as exc:
                consecutive_failures += 1
                if consecutive_failures >= _MAX_CONSECUTIVE_TICK_FAILURES:
                    LOGGER.error(
                        "WebSocket broadcast tick failed %d consecutive times; escalating.",
                        consecutive_failures,
                        exc_info=True,
                    )
                    raise BroadcastTickLoopFailure(
                        consecutive_failures=consecutive_failures,
                        cause=exc,
                    ) from exc
                LOGGER.warning(
                    "WebSocket broadcast tick failed (%d consecutive); will retry.",
                    consecutive_failures,
                    exc_info=True,
                )
            else:
                consecutive_failures = 0
                self._ingest_diagnostics.note_ws_publish(
                    connection_count=len(self._connections),
                    duration_s=max(0.0, anyio.current_time() - tick_start),
                )
            await anyio.sleep(max(0.0, interval_s - (anyio.current_time() - tick_start)))


def _serialize(shared: LiveWsPayload, selected_sensor_id: str | None) -> str:
    """Serialize the payload for one selection; defaults to the first sensor."""
    sensors = shared["sensors"]
    active = selected_sensor_id
    if active is None and sensors:
        active = sensors[0]["id"]
    payload: LiveWsPayload = {**shared, "selected_sensor_id": active}
    try:
        try:
            return json_text_dumps(payload)
        except (TypeError, ValueError, OverflowError):
            sanitized, had_non_finite = sanitize_for_json(payload)
            if had_non_finite:
                LOGGER.warning(
                    "WebSocket payload for sensor %r contained NaN/Inf values; replaced with null.",
                    selected_sensor_id,
                )
            return json_text_dumps(sanitized)
    except _BUILD_FAILURE_EXCEPTIONS:
        LOGGER.error(
            "WebSocket payload serialization failed for sensor %r; sending error payload.",
            selected_sensor_id,
            exc_info=True,
        )
        return ERROR_PAYLOAD_TEXT
