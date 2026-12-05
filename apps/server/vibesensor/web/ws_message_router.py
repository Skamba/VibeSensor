"""WebSocket client-message parsing and routing."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from fastapi import WebSocket
from pydantic import TypeAdapter, ValidationError

from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.live.payload_types import WsSensorSelectionPayload

if TYPE_CHECKING:
    from vibesensor.live.broadcaster import LiveBroadcaster

LOGGER = logging.getLogger(__name__)

_WS_SENSOR_SELECTION_ADAPTER = TypeAdapter(WsSensorSelectionPayload)
# A selection message is a few dozen characters; parsing a longer one only
# costs time. It also bounds nesting to a depth of 2048, which CPython 3.13's
# json parses; a build or version with a smaller C stack limit raises
# RecursionError instead, which is caught as a malformed message.
_MAX_MESSAGE_CHARS = 4096


def route_ws_message(
    broadcaster: LiveBroadcaster,
    ws: WebSocket,
    message: str,
) -> None:
    """Parse one client message and apply supported websocket actions."""

    if len(message) > _MAX_MESSAGE_CHARS:
        LOGGER.debug("Ignoring WS message of %d characters", len(message))
        return
    try:
        payload = json.loads(message)
    except (json.JSONDecodeError, RecursionError):
        LOGGER.debug("Ignoring malformed WS message (not valid JSON)")
        return
    if not isinstance(payload, dict):
        LOGGER.debug(
            "Ignoring WS message with unexpected type %s (expected dict)",
            type(payload).__name__,
        )
        return
    try:
        typed_payload = _WS_SENSOR_SELECTION_ADAPTER.validate_python(payload)
    except ValidationError:
        LOGGER.debug("Ignoring invalid WS message payload: %r", payload)
        return
    if "sensor_id" not in typed_payload:
        LOGGER.debug(
            "Ignoring WS message dict with no recognized keys: %s",
            list(payload.keys()),
        )
        return
    value = typed_payload["sensor_id"]
    if value is None:
        broadcaster.select(ws, None)
        return
    try:
        normalized = normalize_sensor_id(value)
    except ValueError:
        LOGGER.debug(
            "Ignoring invalid sensor_id value in WS message: %r",
            value,
        )
        return
    broadcaster.select(ws, normalized)
