"""SpeedSourceConfig codec and partial updates."""

from __future__ import annotations

import math

import pytest

from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.speed.speed_source_config import SpeedSourceConfig


def test_from_dict_reads_camel_case_keys() -> None:
    config = SpeedSourceConfig.from_dict(
        {"speedSource": "manual", "manualSpeedKph": 80.0, "staleTimeoutS": 5.0}
    )
    assert (config.speed_source, config.manual_speed_kph, config.stale_timeout_s) == (
        "manual",
        80.0,
        5.0,
    )


def test_invalid_speed_source_defaults_to_gps() -> None:
    assert SpeedSourceConfig.from_dict({"speedSource": "invalid"}).speed_source == "gps"


@pytest.mark.parametrize(
    ("payload", "expected_timeout_s"),
    [
        pytest.param({}, 10.0, id="default"),
        pytest.param({"speedSource": "gps", "staleTimeoutS": 30}, 30.0, id="camel-case"),
        pytest.param({"staleTimeoutS": 0.1}, 3.0, id="clamped-low"),
        pytest.param({"staleTimeoutS": 999}, 120.0, id="clamped-high"),
    ],
)
def test_speed_source_config_stale_timeout_contract(
    payload: dict[str, object],
    expected_timeout_s: float,
) -> None:
    cfg = SpeedSourceConfig.from_dict(payload)
    assert cfg.stale_timeout_s == expected_timeout_s

    cfg = cfg.updated({"staleTimeoutS": 45})
    assert cfg.to_dict()["staleTimeoutS"] == 45.0


def test_roundtrip_normalizes_the_obd_device_mac() -> None:
    config = SpeedSourceConfig.from_dict(
        {
            "speedSource": "obd2",
            "obdDeviceMac": "02:00:00:00:00:4D",
            "obdDeviceName": "OBDLink MX+ 80163",
        }
    )
    payload = config.to_dict()
    assert payload["speedSource"] == "obd2"
    assert payload["obdDeviceMac"] == "02000000004d"
    assert payload["obdDeviceName"] == "OBDLink MX+ 80163"


def test_an_update_changes_only_the_keys_it_sends() -> None:
    config = SpeedSourceConfig()
    config = config.updated({"speedSource": "manual", "manualSpeedKph": 80.0})
    assert (config.speed_source, config.manual_speed_kph) == ("manual", 80.0)

    config = config.updated({"staleTimeoutS": 5})
    assert config.manual_speed_kph == 80.0, "a partial update must keep the manual speed"

    config = config.updated({"manualSpeedKph": 100.0})
    assert config.manual_speed_kph == 100.0

    config = config.updated({"speedSource": "gps", "manualSpeedKph": None})
    assert config.manual_speed_kph is None


def test_an_update_clears_obd_name_when_mac_clears() -> None:
    config = SpeedSourceConfig.from_dict(
        {
            "speedSource": "obd2",
            "obdDeviceMac": "02:00:00:00:00:4D",
            "obdDeviceName": "OBDLink MX+ 80163",
        }
    )
    config = config.updated({"obdDeviceMac": None})
    assert config.obd_device_mac is None
    assert config.obd_device_name is None


def test_a_paired_adapter_is_the_source_until_the_user_chooses_one() -> None:
    config = SpeedSourceConfig()
    config = config.updated({"obdDeviceMac": "02:00:00:00:00:4D"})
    assert (config.speed_source, config.speed_source_chosen) == ("obd2", False)

    # Unpairing goes back to the default.
    config = config.updated({"obdDeviceMac": None})
    assert config.speed_source == "gps"


def test_an_explicit_choice_is_never_overridden_by_pairing() -> None:
    config = SpeedSourceConfig()
    config = config.updated({"speedSource": "gps"})
    config = config.updated({"obdDeviceMac": "02:00:00:00:00:4D"})

    assert (config.speed_source, config.speed_source_chosen) == ("gps", True)
    reloaded = SpeedSourceConfig.from_dict(config.to_dict())
    assert (reloaded.speed_source, reloaded.speed_source_chosen) == ("gps", True)


def test_settings_saved_before_the_choice_was_recorded() -> None:
    """GPS was the default, so a stored GPS with a paired adapter was never a choice."""
    legacy_gps = SpeedSourceConfig.from_dict(
        {"speedSource": "gps", "obdDeviceMac": "02000000004d", "staleTimeoutS": 10}
    )
    legacy_manual = SpeedSourceConfig.from_dict(
        {"speedSource": "manual", "manualSpeedKph": 80.0, "obdDeviceMac": "02000000004d"}
    )

    assert (legacy_gps.speed_source, legacy_gps.speed_source_chosen) == ("obd2", False)
    assert (legacy_manual.speed_source, legacy_manual.speed_source_chosen) == ("manual", True)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(50, 50.0, id="integer"),
        pytest.param(0.1, 0.1, id="smallest"),
        pytest.param(500, 500.0, id="upper-bound"),
        pytest.param(500.1, None, id="above-upper-bound"),
        pytest.param(0, None, id="zero"),
        pytest.param(-1, None, id="negative"),
        pytest.param(math.inf, None, id="inf"),
        pytest.param(math.nan, None, id="nan"),
        pytest.param(True, None, id="bool"),
        pytest.param(None, None, id="none"),
        pytest.param("fast", None, id="text"),
        pytest.param([], None, id="list"),
    ],
)
def test_only_a_positive_finite_manual_speed_is_accepted(
    value: object, expected: float | None
) -> None:
    assert SpeedSourceConfig.from_dict({"manualSpeedKph": value}).manual_speed_kph == expected


def test_selecting_manual_without_a_speed_is_refused() -> None:
    with pytest.raises(ValueError, match="requires manual_speed_kph"):
        SpeedSourceConfig().updated({"speedSource": SpeedSourceKind.MANUAL})
