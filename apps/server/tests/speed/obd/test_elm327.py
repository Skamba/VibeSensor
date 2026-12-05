from __future__ import annotations

import pytest

from vibesensor.speed.obd.elm327 import (
    elm_response_has_no_data,
    normalize_elm_response,
    parse_pid_010c_rpm,
    parse_pid_010d_speed_kmh,
)


def test_normalize_elm_response_strips_echo_and_prompt() -> None:
    raw = b"010D\r\r410D28\r>"

    assert normalize_elm_response("010D", raw) == "410D28"


@pytest.mark.parametrize("response", ["NO DATA", "STOPPED"])
def test_no_data_responses_are_recognised(response: str) -> None:
    assert elm_response_has_no_data(response)


@pytest.mark.parametrize(
    ("response", "speed_kmh"),
    [
        ("SEARCHING...\r410D28", 40.0),
        # Two ECUs answer; both report the same speed, the first is used.
        ("41 0D 28\n41 0D 28", 40.0),
        # CAN headers switched on by another tool.
        ("7E8 03 41 0D 3C", 60.0),
        ("410D", None),  # truncated before the data byte
        ("41 0D", None),
        ("?", None),
        ("", None),
        ("CAN ERROR", None),
        ("410C1AF8", None),  # the answer to a different PID
        ("BUS BUSY\n410D28", None),
        ("unable to connect", None),
        ("NO DATA", None),
        ("STOPPED", None),
    ],
)
def test_parse_speed_from_awkward_adapter_output(response: str, speed_kmh: float | None) -> None:
    assert parse_pid_010d_speed_kmh(response) == speed_kmh


@pytest.mark.parametrize(
    ("response", "rpm"),
    [
        ("41 0C 1A F8", 0x1AF8 / 4.0),
        ("41 0C 0B B8\n41 0C 0B B8", 750.0),
        ("7E8 04 41 0C 0B B8", 750.0),
        ("410C0B", None),  # one of two data bytes
        ("410C", None),
        ("?", None),
        ("410D28", None),
        ("BUFFER FULL", None),
        ("DATA ERROR\n410C0BB8", None),
    ],
)
def test_parse_rpm_from_awkward_adapter_output(response: str, rpm: float | None) -> None:
    assert parse_pid_010c_rpm(response) == rpm
