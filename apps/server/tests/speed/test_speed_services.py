"""``SpeedSourceService``: which speed counts now, for a window, and in the status."""

from __future__ import annotations

import time
from dataclasses import replace

import pytest
from test_support.obd_runtime import OBD_CONFIG, OBD_DEVICE, build_obd_runtime_parts, pid_read
from test_support.speed import manual_speed, observed_speed, set_gps

from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.speed.gps_speed import GPSSpeedMonitor
from vibesensor.speed.gpsd_message_handler import TpvReport
from vibesensor.speed.obd.polling import ObdPollResult
from vibesensor.speed.source_coordinator import SpeedSourceService
from vibesensor.speed.speed_resolution import AlignedSpeedContext
from vibesensor.speed.speed_source_config import SpeedSourceConfig

_GPS_WITH_FALLBACK = SpeedSourceConfig(manual_speed_kph=36.0, stale_timeout_s=5.0)

# Seconds since the GPS speed the snapshot reports.
_FRESH = pytest.approx(0.0, abs=0.5)


@pytest.mark.parametrize(
    ("config", "gps_age_s", "connection_state", "expected"),
    [
        pytest.param(manual_speed(36.0), 0.0, "connected", (10.0, "manual"), id="manual"),
        pytest.param(manual_speed(36.0), None, "disabled", (10.0, "manual"), id="manual-no-gps"),
        pytest.param(_GPS_WITH_FALLBACK, 4.0, "connected", (20.0, "gps"), id="fresh"),
        pytest.param(_GPS_WITH_FALLBACK, 6.0, "connected", (10.0, "fallback_manual"), id="stale"),
        pytest.param(_GPS_WITH_FALLBACK, None, "connected", (10.0, "fallback_manual"), id="no-fix"),
        pytest.param(
            _GPS_WITH_FALLBACK, None, "disconnected", (10.0, "fallback_manual"), id="no-gpsd"
        ),
        pytest.param(_GPS_WITH_FALLBACK, None, "disabled", (None, "none"), id="gps-off"),
        pytest.param(SpeedSourceConfig(), 4.0, "connected", (20.0, "gps"), id="no-manual-fresh"),
        pytest.param(SpeedSourceConfig(), 11.0, "connected", (None, "none"), id="no-manual-stale"),
        pytest.param(SpeedSourceConfig(), None, "connected", (None, "none"), id="nothing"),
    ],
)
def test_the_speed_in_use(
    config: SpeedSourceConfig,
    gps_age_s: float | None,
    connection_state: str,
    expected: tuple[float | None, str],
) -> None:
    gps = GPSSpeedMonitor(gps_enabled=True)
    set_gps(
        gps,
        None if gps_age_s is None else 20.0,
        age_s=gps_age_s or 0.0,
        connection_state=connection_state,
    )
    service = observed_speed(gps)
    service.apply_settings(config)

    resolution = service.resolve_speed()

    assert resolution.source == expected[1]
    assert resolution.speed_mps == (None if expected[0] is None else pytest.approx(expected[0]))
    assert resolution.fallback_active is (expected[1] == "fallback_manual")


@pytest.mark.parametrize(
    ("gps_enabled", "gps_speed", "config", "expected"),
    [
        pytest.param(
            False,
            {"speed_mps": None},
            SpeedSourceConfig(),
            {
                "connection_state": "disabled",
                "raw_speed_kmh": None,
                "effective_speed_kmh": None,
                "fix_dimension": "none",
                "speed_confidence": "low",
                "speed_source": "none",
                "stale_timeout_s": 10.0,
                "last_update_age_s": None,
                "reconnect_delay_s": None,
            },
            id="disabled",
        ),
        pytest.param(
            True,
            {
                "speed_mps": 10.0,
                "connection_state": "connected",
                "device": "/dev/ttyUSB0",
                "fix": TpvReport(mode=2, epx=4.2, epy=5.1, epv=8.0),
            },
            SpeedSourceConfig(),
            {
                "connection_state": "connected",
                "raw_speed_kmh": 36.0,
                "effective_speed_kmh": 36.0,
                "device": "/dev/ttyUSB0",
                "epx_m": 4.2,
                "epy_m": 5.1,
                "epv_m": 8.0,
                "fix_mode": 2,
                "fix_dimension": "2d",
                "speed_confidence": "medium",
                "speed_source": "gps",
                "fallback_active": False,
                "last_update_age_s": _FRESH,
                "reconnect_delay_s": None,
            },
            id="accurate-2d-fix",
        ),
        pytest.param(
            True,
            {"speed_mps": 10.0, "connection_state": "connected", "fix": TpvReport(mode=2)},
            SpeedSourceConfig(),
            {"fix_dimension": "2d", "speed_confidence": "low"},
            id="2d-fix-without-accuracy",
        ),
        pytest.param(
            True,
            {"speed_mps": 10.0, "connection_state": "connected", "fix": TpvReport(mode=3)},
            SpeedSourceConfig(),
            {"fix_dimension": "3d", "speed_confidence": "high"},
            id="3d-fix",
        ),
        pytest.param(
            True,
            {"speed_mps": 10.0, "age_s": 20.0, "connection_state": "connected"},
            SpeedSourceConfig(manual_speed_kph=90.0, stale_timeout_s=5.0),
            {
                "connection_state": "stale",
                "raw_speed_kmh": 36.0,
                "effective_speed_kmh": 90.0,
                "speed_source": "fallback_manual",
                "fallback_active": True,
                "stale_timeout_s": 5.0,
                "last_update_age_s": pytest.approx(20.0, abs=0.5),
            },
            id="stale-falls-back",
        ),
        pytest.param(
            True,
            {
                "speed_mps": None,
                "connection_state": "disconnected",
                "last_error": "refused",
                "reconnect_delay_s": 4.0,
            },
            SpeedSourceConfig(),
            {
                "connection_state": "disconnected",
                "effective_speed_kmh": None,
                "last_error": "refused",
                "reconnect_delay_s": 4.0,
            },
            id="disconnected-shows-the-reconnect-delay",
        ),
    ],
)
def test_the_gps_status(
    gps_enabled: bool,
    gps_speed: dict[str, object],
    config: SpeedSourceConfig,
    expected: dict[str, object],
) -> None:
    gps = GPSSpeedMonitor(gps_enabled=gps_enabled)
    set_gps(gps, **gps_speed)  # type: ignore[arg-type]
    service = observed_speed(gps)
    service.apply_settings(config)

    status = service.status_snapshot()

    assert status.gps_enabled is gps_enabled
    assert {name: getattr(status, name) for name in expected} == expected


def test_the_status_shows_how_long_the_receiver_waits_for_a_fix() -> None:
    gps = GPSSpeedMonitor(gps_enabled=True)
    set_gps(gps, None, device="/dev/ttyACM0", fix_wait_since_s=time.monotonic() - 12.0)

    assert observed_speed(gps).status_snapshot().fix_wait_s == pytest.approx(12.0, abs=0.5)


def test_with_obd_selected_the_adapter_gives_speed_rpm_and_status() -> None:
    gps = GPSSpeedMonitor(gps_enabled=True)
    set_gps(gps, 5.0)
    now_s = time.monotonic()
    obd = build_obd_runtime_parts(clock=time.monotonic).obd
    service = SpeedSourceService(gps_monitor=gps, obd=obd)
    service.apply_settings(OBD_CONFIG)
    obd.mark_connected(replace(OBD_DEVICE, connected=True))
    obd.apply_poll_result(
        ObdPollResult(
            rpm=pid_read(2150.0, started_at_s=now_s), speed=pid_read(43.2, started_at_s=now_s)
        )
    )

    assert service.selected_source is SpeedSourceKind.OBD2
    assert service.resolve_speed() == (pytest.approx(12.0), "obd2")
    assert service.engine_rpm == 2150.0
    status = service.status_snapshot()
    assert status.device == "OBDLink MX+ (02000000004d)"
    assert (status.raw_speed_kmh, status.speed_source) == (pytest.approx(43.2), "obd2")
    # The GPS speed is recorded beside the one in use.
    assert service.speed_context_at(now_s) == AlignedSpeedContext(
        source="obd2",
        speed_mps=pytest.approx(12.0),
        gps_speed_mps=5.0,
        engine_rpm=2150.0,
    )

    service.apply_settings(SpeedSourceConfig())
    assert service.engine_rpm is None
    assert service.speed_context_at(now_s) == AlignedSpeedContext("gps", 5.0, 5.0)


def test_a_window_gets_a_manual_speed_only_when_that_is_selected() -> None:
    service = observed_speed(GPSSpeedMonitor(gps_enabled=True))
    service.apply_settings(manual_speed(36.0))
    assert service.speed_context_at(1.0) == AlignedSpeedContext("manual", pytest.approx(10.0), None)

    # The fallback speed is no measurement of the window.
    service.apply_settings(_GPS_WITH_FALLBACK)
    assert service.speed_context_at(1.0) == AlignedSpeedContext("gps", None, None)
