"""Partial updates and value limits of the speed-source settings."""

from __future__ import annotations

import math

import pytest

from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.speed.speed_source_config import SpeedSourceConfig

_MAC = "02:00:00:00:00:4D"


@pytest.mark.parametrize(
    ("stale_timeout_s", "expected"),
    [
        pytest.param(30, 30.0, id="in-range"),
        pytest.param(0.1, 3.0, id="clamped-low"),
        pytest.param(999, 120.0, id="clamped-high"),
    ],
)
def test_the_stale_timeout_is_clamped(stale_timeout_s: float, expected: float) -> None:
    assert SpeedSourceConfig().updated(stale_timeout_s=stale_timeout_s).stale_timeout_s == expected


def test_an_update_changes_only_the_settings_it_names() -> None:
    config = SpeedSourceConfig()
    config = config.updated(speed_source=SpeedSourceKind.MANUAL, manual_speed_kph=80.0)
    assert (config.speed_source, config.manual_speed_kph) == ("manual", 80.0)

    config = config.updated(stale_timeout_s=5)
    assert config.manual_speed_kph == 80.0, "a partial update must keep the manual speed"

    config = config.updated(manual_speed_kph=100.0)
    assert config.manual_speed_kph == 100.0

    config = config.updated(speed_source=SpeedSourceKind.GPS, manual_speed_kph=None)
    assert config.manual_speed_kph is None


def test_an_update_normalizes_the_adapter_and_clears_its_name_with_it() -> None:
    config = SpeedSourceConfig().updated(obd_device_mac=_MAC, obd_device_name=" OBDLink MX+ ")
    assert (config.obd_device_mac, config.obd_device_name) == ("02000000004d", "OBDLink MX+")

    config = config.updated(obd_device_mac=None)
    assert (config.obd_device_mac, config.obd_device_name) == (None, None)


def test_a_paired_adapter_is_the_source_until_the_user_chooses_one() -> None:
    config = SpeedSourceConfig().updated(obd_device_mac=_MAC)
    assert (config.speed_source, config.speed_source_chosen) == ("obd2", False)

    # Unpairing goes back to the default.
    assert config.updated(obd_device_mac=None).speed_source == "gps"


def test_an_explicit_choice_is_never_overridden_by_pairing() -> None:
    config = SpeedSourceConfig().updated(speed_source=SpeedSourceKind.GPS)
    config = config.updated(obd_device_mac=_MAC)

    assert (config.speed_source, config.speed_source_chosen) == ("gps", True)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(0.1, 0.1, id="smallest"),
        pytest.param(500, 500.0, id="upper-bound"),
        pytest.param(500.1, None, id="above-upper-bound"),
        pytest.param(0, None, id="zero"),
        pytest.param(-1, None, id="negative"),
        pytest.param(math.inf, None, id="inf"),
        pytest.param(math.nan, None, id="nan"),
    ],
)
def test_only_a_positive_finite_manual_speed_is_accepted(
    value: float, expected: float | None
) -> None:
    assert SpeedSourceConfig().updated(manual_speed_kph=value).manual_speed_kph == expected


def test_selecting_manual_without_a_speed_is_refused() -> None:
    with pytest.raises(ValueError, match="requires manual_speed_kph"):
        SpeedSourceConfig().updated(speed_source=SpeedSourceKind.MANUAL)
