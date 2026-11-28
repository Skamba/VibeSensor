"""Production-shaped speed views for tests that drive a real ``GPSSpeedMonitor``."""

from __future__ import annotations

from vibesensor.speed.gps_speed import GPSSpeedMonitor
from vibesensor.speed.obd.service import ObdService
from vibesensor.speed.source_coordinator import SpeedSourceService

__all__ = ["observed_speed"]


def observed_speed(gps_monitor: GPSSpeedMonitor) -> SpeedSourceService:
    """Return the selected-source speed view over *gps_monitor* (OBD idle), as wired in prod."""
    return SpeedSourceService(gps_monitor=gps_monitor, obd=ObdService())
