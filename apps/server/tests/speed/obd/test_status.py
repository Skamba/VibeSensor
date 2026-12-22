"""The operator hint shown with the OBD status."""

from __future__ import annotations

import dataclasses

import pytest

from vibesensor.speed.obd.models import ObdStatusSnapshot
from vibesensor.web.obd_status_presentation import obd_debug_hint


def _admin_snapshot(**changes: object) -> ObdStatusSnapshot:
    """A paired, trusted, connected adapter; *changes* break one thing."""
    snapshot = ObdStatusSnapshot(
        configured_device_mac="02000000004d",
        configured_device_name="OBDLink MX+",
        connection_state="connected",
        device_mac="02000000004d",
        device_name="OBDLink MX+",
        paired=True,
        trusted=True,
        connected=True,
        rfcomm_channel=1,
        last_sample_age_s=0.2,
        last_speed_kmh=50.0,
        last_rpm=2000.0,
        rpm_sample_age_s=0.2,
        rpm_target_interval_ms=75,
        rpm_effective_hz=12.0,
        request_rtt_ms=40.0,
        timeout_count=0,
        error_count=0,
        poll_mode="rpm_priority",
        backoff_active=False,
        last_error=None,
        last_raw_response=None,
        reconnect_delay_s=None,
    )
    return dataclasses.replace(snapshot, **changes)


@pytest.mark.parametrize(
    ("changes", "hint"),
    [
        ({}, None),
        ({"helper_error": "privileged helper socket missing"}, "install_pi.sh"),
        ({"helper_error": "bluetoothctl exited 1"}, "power-cycling the adapter"),
        ({"last_error": "Privileged helper unavailable"}, "install_pi.sh"),
        ({"configured_device_mac": None}, "Pair a Bluetooth OBD adapter"),
        ({"paired": False}, "no longer paired"),
        ({"trusted": False}, "Trust the configured OBD adapter"),
        ({"rfcomm_channel": None}, "no RFCOMM serial channel"),
        ({"connection_state": "disconnected"}, "retrying automatically"),
        # The first problem in the order an operator should fix them wins.
        ({"paired": False, "trusted": False, "rfcomm_channel": None}, "no longer paired"),
    ],
)
def test_the_operator_hint_names_the_first_thing_to_fix(
    changes: dict[str, object], hint: str | None
) -> None:
    found = obd_debug_hint(_admin_snapshot(**changes))

    if hint is None:
        assert found is None
    else:
        assert found is not None and hint in found
