"""Tests for GPSD message classification and field extraction."""

from __future__ import annotations

import math

import pytest

from vibesensor.speed.gpsd_message_handler import (
    GpsdReceivers,
    TpvReport,
    classify_gpsd_message,
)


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # gpsd greets every client with its VERSION, receiver or not.
        pytest.param({"class": "VERSION", "rev": "3.25"}, None, id="version_is_no_receiver"),
        pytest.param(
            {"class": "DEVICES", "devices": []},
            GpsdReceivers(added=(), replaces_all=True),
            id="devices_empty",
        ),
        pytest.param(
            {
                "class": "DEVICES",
                "devices": [
                    {"class": "DEVICE", "path": "/dev/ttyACM0", "activated": "2026-10-06T10:00Z"},
                    {"class": "DEVICE"},
                    "junk",
                ],
            },
            GpsdReceivers(added=("/dev/ttyACM0",), replaces_all=True),
            id="devices_listed",
        ),
        pytest.param({"class": "DEVICES"}, None, id="devices_missing_list"),
        pytest.param(
            {"class": "DEVICE", "path": "/dev/ttyUSB0", "activated": "2026-10-06T10:00Z"},
            GpsdReceivers(added=("/dev/ttyUSB0",)),
            id="device_hot_added",
        ),
        pytest.param(
            {"class": "DEVICE", "path": "/dev/ttyUSB0", "activated": 0},
            GpsdReceivers(added=(), removed=("/dev/ttyUSB0",)),
            id="device_unplugged",
        ),
        pytest.param({"class": "DEVICE", "activated": 0}, None, id="device_without_path"),
        pytest.param(
            {
                "class": "TPV",
                "mode": 3,
                "speed": 12.5,
                "epx": 1.0,
                "epy": 2.0,
                "epv": 3.0,
                "device": "/dev/ttyS0",
            },
            TpvReport(
                mode=3,
                speed=12.5,
                epx=1.0,
                epy=2.0,
                epv=3.0,
                device="/dev/ttyS0",
            ),
            id="tpv_full",
        ),
        pytest.param({"class": "SKY"}, None, id="unsupported_class"),
        pytest.param({"speed": 10.0}, None, id="missing_class"),
    ],
)
def test_classifies_gpsd_messages(payload: dict[str, object], expected: object) -> None:
    assert classify_gpsd_message(payload) == expected


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        pytest.param({}, TpvReport(), id="minimal"),
        pytest.param({"mode": True, "speed": True, "epx": True}, TpvReport(), id="bools"),
        pytest.param({"mode": 3.0}, TpvReport(), id="fractional_mode"),
        pytest.param({"speed": math.nan, "epx": math.nan}, TpvReport(), id="nan"),
        pytest.param({"speed": math.inf, "epy": math.inf}, TpvReport(), id="infinite"),
        pytest.param({"epx": -1.0, "epy": 0.0}, TpvReport(epy=0.0), id="negative_error"),
        pytest.param({"device": ""}, TpvReport(), id="empty_device"),
        pytest.param({"device": 42}, TpvReport(), id="device_is_no_text"),
    ],
)
def test_unusable_tpv_fields_are_missing(fields: dict[str, object], expected: TpvReport) -> None:
    assert classify_gpsd_message({"class": "TPV", **fields}) == expected
