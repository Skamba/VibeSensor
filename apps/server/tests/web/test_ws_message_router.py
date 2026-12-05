"""Adversarial client-message coverage for WebSocket routing."""

from __future__ import annotations

import json
from unittest.mock import create_autospec

import pytest
from fastapi import WebSocket

from vibesensor.live.broadcaster import LiveBroadcaster
from vibesensor.web.ws_message_router import route_ws_message


@pytest.mark.parametrize(
    "message",
    [
        "not-json",
        json.dumps(["unexpected-list"]),
        json.dumps({"unknown": "field"}),
        json.dumps({"sensor_id": "x" * 4096}),
        json.dumps({"sensor_id": ["bad-type"]}),
        json.dumps({"sensor_id": 123}),
        json.dumps({"sensor_id": "not-a-mac"}),
        "[" * 2000 + "]" * 2000,
        json.dumps({"sensor_id": "aabbccddeeff", "pad": "x" * 5000}),
    ],
    ids=[
        "malformed-json",
        "non-dict-json",
        "unknown-keys",
        "oversized-sensor-id",
        "wrong-sensor-id-type",
        "numeric-sensor-id",
        "not-a-mac-address",
        "nested-past-the-recursion-limit",
        "longer-than-any-selection",
    ],
)
def test_route_ws_message_ignores_invalid_messages(message: str) -> None:
    broadcaster = create_autospec(LiveBroadcaster, instance=True)
    ws = create_autospec(WebSocket, instance=True)

    route_ws_message(broadcaster, ws, message)

    broadcaster.select.assert_not_called()


def test_route_ws_message_applies_valid_selection() -> None:
    broadcaster = create_autospec(LiveBroadcaster, instance=True)
    ws = create_autospec(WebSocket, instance=True)

    route_ws_message(broadcaster, ws, json.dumps({"sensor_id": "AA:BB:CC:DD:EE:FF"}))

    broadcaster.select.assert_called_once_with(ws, "aabbccddeeff")


def test_route_ws_message_clears_selection_when_sensor_id_is_null() -> None:
    broadcaster = create_autospec(LiveBroadcaster, instance=True)
    ws = create_autospec(WebSocket, instance=True)

    route_ws_message(broadcaster, ws, json.dumps({"sensor_id": None}))

    broadcaster.select.assert_called_once_with(ws, None)
