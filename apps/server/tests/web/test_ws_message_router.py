"""Adversarial client-message coverage for WebSocket routing."""

from __future__ import annotations

import json
import logging
from unittest.mock import create_autospec

import pytest
from fastapi import WebSocket

from vibesensor.live.broadcaster import LiveBroadcaster
from vibesensor.web.ws_message_router import route_ws_message

_DEEPEST_NESTING = '{"sensor_id": ' + "[" * 2040 + "]" * 2040 + "}"


@pytest.mark.parametrize(
    ("message", "stopped_by"),
    [
        ("not-json", "Ignoring malformed WS message (not valid JSON)"),
        (json.dumps(["unexpected-list"]), "Ignoring WS message with unexpected type list"),
        (json.dumps({"unknown": "field"}), "Ignoring WS message dict with no recognized keys"),
        (json.dumps({"sensor_id": "x" * 4000}), "Ignoring invalid sensor_id value"),
        (json.dumps({"sensor_id": ["bad-type"]}), "Ignoring invalid WS message payload"),
        (json.dumps({"sensor_id": 123}), "Ignoring invalid WS message payload"),
        (json.dumps({"sensor_id": "not-a-mac"}), "Ignoring invalid sensor_id value"),
        (_DEEPEST_NESTING, "Ignoring invalid WS message payload"),
        (
            json.dumps({"sensor_id": "aabbccddeeff", "pad": "x" * 5000}),
            "Ignoring WS message of 5040 characters",
        ),
    ],
    ids=[
        "malformed-json",
        "non-dict-json",
        "unknown-keys",
        "long-sensor-id-under-the-cap",
        "wrong-sensor-id-type",
        "numeric-sensor-id",
        "not-a-mac-address",
        "deepest-nesting-under-the-cap",
        "longer-than-any-selection",
    ],
)
def test_route_ws_message_ignores_invalid_messages(
    message: str, stopped_by: str, caplog: pytest.LogCaptureFixture
) -> None:
    broadcaster = create_autospec(LiveBroadcaster, instance=True)
    ws = create_autospec(WebSocket, instance=True)

    with caplog.at_level(logging.DEBUG, logger="vibesensor.web.ws_message_router"):
        route_ws_message(broadcaster, ws, message)

    broadcaster.select.assert_not_called()
    assert len(caplog.messages) == 1
    assert caplog.messages[0].startswith(stopped_by), caplog.messages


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


def test_route_ws_message_ignores_nesting_the_parser_cannot_recurse_into(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # CPython 3.13 parses the deepest nesting the size cap allows; an interpreter
    # with a smaller C stack limit raises RecursionError for it instead.
    def _too_deep(_text: str) -> object:
        raise RecursionError("maximum recursion depth exceeded while decoding a JSON array")

    monkeypatch.setattr(json, "loads", _too_deep)
    broadcaster = create_autospec(LiveBroadcaster, instance=True)
    ws = create_autospec(WebSocket, instance=True)

    with caplog.at_level(logging.DEBUG, logger="vibesensor.web.ws_message_router"):
        route_ws_message(broadcaster, ws, _DEEPEST_NESTING)

    broadcaster.select.assert_not_called()
    assert caplog.messages == ["Ignoring malformed WS message (not valid JSON)"]
