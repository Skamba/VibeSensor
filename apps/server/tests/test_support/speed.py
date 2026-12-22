"""Speed sources for tests: a GPS speed of a given age, and the view over a GPS monitor."""

from __future__ import annotations

import time
from dataclasses import replace

from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.speed.gps_speed import GPSSpeedMonitor
from vibesensor.speed.obd.service import ObdService
from vibesensor.speed.source_coordinator import SpeedSourceService
from vibesensor.speed.speed_source_config import SpeedSourceConfig
from vibesensor.speed.timed_observation import TimedValue

__all__ = ["manual_speed", "observed_speed", "set_gps"]


def observed_speed(gps_monitor: GPSSpeedMonitor) -> SpeedSourceService:
    """Return the selected-source speed view over *gps_monitor* (OBD idle), as wired in prod."""
    return SpeedSourceService(gps_monitor=gps_monitor, obd=ObdService())


def manual_speed(speed_kmh: float) -> SpeedSourceConfig:
    """Settings with the manual speed selected."""
    return SpeedSourceConfig(speed_source=SpeedSourceKind.MANUAL, manual_speed_kph=speed_kmh)


def set_gps(
    monitor: GPSSpeedMonitor, speed_mps: float | None, *, age_s: float = 0.0, **state: object
) -> None:
    """Give *monitor* a speed read *age_s* ago (``None``: none), and other ``GpsState`` fields."""
    speed = None if speed_mps is None else TimedValue(speed_mps, time.monotonic() - age_s)
    monitor._state = replace(
        monitor.state, speed=speed, speed_history=() if speed is None else (speed,), **state
    )
