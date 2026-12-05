"""Focused tests for persisted speed-source settings."""

from __future__ import annotations

import threading
from threading import RLock
from typing import cast

import pytest

from vibesensor.settings.services import build_settings_services
from vibesensor.settings.settings_persistence import SettingsPersistenceCoordinator
from vibesensor.settings.speed_source_settings import SpeedSourceSettingsService
from vibesensor.speed.speed_source_config import (
    SpeedSourceConfig,
    SpeedSourceUpdatePayload,
    _parse_manual_speed,
)

_MANUAL_80 = {"speedSource": "manual", "manualSpeedKph": 80}


@pytest.mark.parametrize(
    ("updates", "expected"),
    [
        pytest.param(
            [_MANUAL_80],
            {"speedSource": "manual", "manualSpeedKph": 80.0},
            id="manual",
        ),
        pytest.param(
            [_MANUAL_80, {"speedSource": "gps", "manualSpeedKph": None}],
            {"speedSource": "gps", "manualSpeedKph": None},
            id="gps-clears-manual",
        ),
        pytest.param(
            [{"speedSource": "unknown"}],
            {"speedSource": "gps"},
            id="invalid-source-defaults-to-gps",
        ),
        pytest.param(
            [
                {
                    "speedSource": "obd2",
                    "obdDeviceMac": "02:00:00:00:00:4D",
                    "obdDeviceName": "OBDLink MX+ 80163",
                }
            ],
            {
                "speedSource": "obd2",
                "obdDeviceMac": "02000000004d",
                "obdDeviceName": "OBDLink MX+ 80163",
            },
            id="obd-device-config-normalized",
        ),
    ],
)
def test_speed_source_settings_update(
    updates: list[dict[str, object]], expected: dict[str, object]
) -> None:
    services = build_settings_services()
    for update in updates:
        result = services.speed_source_settings.update_speed_source(update)
    assert {key: result[key] for key in expected} == expected


def test_speed_source_settings_exposes_canonical_config_copy() -> None:
    services = build_settings_services()
    snapshot = services.speed_source_settings.speed_source_config()

    snapshot.speed_source = "manual"

    assert services.speed_source_settings.get_speed_source()["speedSource"] == "gps"


def test_speed_source_settings_update_replaces_runtime_config() -> None:
    services = build_settings_services()
    services.speed_source_settings.update_speed_source(
        {
            "speedSource": "manual",
            "manualSpeedKph": 80,
            "staleTimeoutS": 17,
        }
    )

    persisted = services.speed_source_settings.speed_source_config()
    assert persisted.manual_source_selected is True
    assert persisted.manual_speed_kph == pytest.approx(80.0)
    assert services.speed_source_settings.get_speed_source()["staleTimeoutS"] == pytest.approx(17.0)


def test_speed_source_settings_update_keeps_boundary_payload_shape() -> None:
    services = build_settings_services()
    result = services.speed_source_settings.update_speed_source(
        {
            "speedSource": "obd2",
            "manualSpeedKph": 61,
            "staleTimeoutS": 14,
            "obdDeviceMac": "02000000004d",
            "obdDeviceName": "OBDLink MX+",
        }
    )

    assert result["speedSource"] == "obd2"
    assert result["manualSpeedKph"] == pytest.approx(61.0)
    assert result["obdDeviceMac"] == "02000000004d"
    assert result["obdDeviceName"] == "OBDLink MX+"


def test_parse_manual_speed_returns_none_for_invalid() -> None:
    assert _parse_manual_speed(None) is None
    assert _parse_manual_speed("not_a_number") is None
    assert _parse_manual_speed(-5) is None
    assert _parse_manual_speed(0) is None
    assert _parse_manual_speed(60) == 60.0


class _ContentionLock:
    """The coordinator's RLock, signalling when another thread has to wait for it."""

    def __init__(self, waiting: threading.Event) -> None:
        self._lock = threading.RLock()
        self._waiting = waiting

    def __enter__(self) -> bool:
        if not self._lock.acquire(blocking=False):
            self._waiting.set()
            self._lock.acquire()
        return True

    def __exit__(self, *_exc: object) -> None:
        self._lock.release()


def test_concurrent_speed_source_updates_keep_both_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pairing an adapter while the user edits the timeout must keep both.

    Each update used to build its whole new config from the stored one before
    taking the settings lock, so the later write dropped the other's change.
    """
    second_done_or_waiting = threading.Event()
    coordinator = SettingsPersistenceCoordinator()
    coordinator._lock = cast(RLock, _ContentionLock(second_done_or_waiting))
    service = SpeedSourceSettingsService(coordinator)

    def edit_timeout() -> None:
        service.update_speed_source({"staleTimeoutS": 30.0})
        second_done_or_waiting.set()

    second = threading.Thread(target=edit_timeout)
    original_updated = SpeedSourceConfig.updated
    started = False

    def updated(config: SpeedSourceConfig, data: SpeedSourceUpdatePayload) -> SpeedSourceConfig:
        nonlocal started
        result = original_updated(config, data)
        if not started:
            # The pairing has read the stored config: the user's edit arrives now.
            started = True
            second.start()
            assert second_done_or_waiting.wait(timeout=10.0)
        return result

    monkeypatch.setattr(SpeedSourceConfig, "updated", updated)
    service.update_speed_source({"obdDeviceMac": "02:00:00:00:00:4D", "obdDeviceName": "OBDLink"})
    second.join(timeout=10.0)

    config = service.get_speed_source()
    assert (config["staleTimeoutS"], config.get("obdDeviceMac")) == (30.0, "02000000004d")
