"""Guard runtime speed-source synchronization between settings and the monitor."""

from __future__ import annotations

import pytest

from vibesensor.settings.services import SettingsServices, build_settings_services
from vibesensor.settings.speed_source_settings import SpeedSourceSettingsService
from vibesensor.speed.speed_source_config import SpeedSourceUpdatePayload


class _FakeSpeedSourceSync:
    def __init__(self) -> None:
        self.calls: list[dict[str, object | None]] = []

    def apply_speed_source_settings(
        self,
        *,
        effective_speed_kmh: float | None,
        manual_source_selected: bool,
        stale_timeout_s: float | None = None,
        selected_source=None,
        obd_device_mac: str | None = None,
        obd_device_name: str | None = None,
    ) -> float | None:
        self.calls.append(
            {
                "effective_speed_kmh": effective_speed_kmh,
                "manual_source_selected": manual_source_selected,
                "stale_timeout_s": stale_timeout_s,
                "selected_source": selected_source,
                "obd_device_mac": obd_device_mac,
                "obd_device_name": obd_device_name,
            }
        )
        return effective_speed_kmh


def _persisted_services(data: SpeedSourceUpdatePayload) -> SettingsServices:
    services = build_settings_services()
    services.speed_source_settings.update_speed_source(data)
    return services


def test_sync_all_pushes_current_speed_source_to_monitor() -> None:
    services = _persisted_services(
        {
            "speedSource": "manual",
            "manualSpeedKph": 80,
            "staleTimeoutS": 17,
        }
    )
    monitor = _FakeSpeedSourceSync()

    SpeedSourceSettingsService(services.coordinator, monitor).sync_all()

    assert monitor.calls == [
        {
            "effective_speed_kmh": pytest.approx(80.0),
            "manual_source_selected": True,
            "stale_timeout_s": pytest.approx(17.0),
            "selected_source": "manual",
            "obd_device_mac": None,
            "obd_device_name": None,
        }
    ]


def test_sync_all_keeps_live_source_manual_fallback_and_obd_device() -> None:
    services = _persisted_services(
        {
            "speedSource": "obd2",
            "manualSpeedKph": 54,
            "staleTimeoutS": 12,
            "obdDeviceMac": "02000000004d",
            "obdDeviceName": "OBDLink MX+",
        }
    )
    monitor = _FakeSpeedSourceSync()

    SpeedSourceSettingsService(services.coordinator, monitor).sync_all()

    assert monitor.calls == [
        {
            "effective_speed_kmh": pytest.approx(54.0),
            "manual_source_selected": False,
            "stale_timeout_s": pytest.approx(12.0),
            "selected_source": "obd2",
            "obd_device_mac": "02000000004d",
            "obd_device_name": "OBDLink MX+",
        }
    ]


def test_speed_source_service_updates_store_and_runtime() -> None:
    monitor = _FakeSpeedSourceSync()
    service = build_settings_services(speed_control=monitor).speed_source_settings

    result = service.update_speed_source({"speedSource": "manual", "manualSpeedKph": 42})

    assert result["speedSource"] == "manual"
    assert service.get_speed_source()["manualSpeedKph"] == pytest.approx(42.0)
    assert monitor.calls == [
        {
            "effective_speed_kmh": pytest.approx(42.0),
            "manual_source_selected": True,
            "stale_timeout_s": pytest.approx(10.0),
            "selected_source": "manual",
            "obd_device_mac": None,
            "obd_device_name": None,
        }
    ]
