"""The stored speed-source settings reach the running speed source."""

from __future__ import annotations

from vibesensor.settings.services import build_settings_services
from vibesensor.settings.speed_source_settings import SpeedSourceSettingsService
from vibesensor.speed.speed_source_config import SpeedSourceConfig


class _FakeSpeedControl:
    def __init__(self) -> None:
        self.applied: list[SpeedSourceConfig] = []

    def apply_settings(self, config: SpeedSourceConfig) -> None:
        self.applied.append(config)


def test_start_up_applies_the_stored_settings() -> None:
    services = build_settings_services()
    services.speed_source_settings.update_speed_source(
        {
            "speedSource": "obd2",
            "manualSpeedKph": 54,
            "staleTimeoutS": 7,
            "obdDeviceMac": "02000000004d",
            "obdDeviceName": "OBDLink MX+",
        }
    )
    speed_control = _FakeSpeedControl()

    SpeedSourceSettingsService(services.persistence, speed_control).sync_all()

    assert speed_control.applied == [
        SpeedSourceConfig("obd2", 54.0, 7.0, "02000000004d", "OBDLink MX+", True)
    ]


def test_an_update_is_stored_and_applied() -> None:
    speed_control = _FakeSpeedControl()
    service = build_settings_services(speed_control=speed_control).speed_source_settings

    result = service.update_speed_source({"speedSource": "manual", "manualSpeedKph": 42})

    assert (result["speedSource"], result["manualSpeedKph"]) == ("manual", 42.0)
    assert speed_control.applied == [service.speed_source_config()]
