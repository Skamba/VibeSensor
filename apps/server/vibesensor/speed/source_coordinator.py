"""The selected speed source over GPS, the OBD service and the manual speed."""

from __future__ import annotations

import time
from typing import Literal

from vibesensor.common.units import MPS_TO_KMH
from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.speed.gps_speed import GPSSpeedMonitor, GpsState
from vibesensor.speed.obd.models import ObdStatusSnapshot
from vibesensor.speed.obd.service import ObdService
from vibesensor.speed.speed_resolution import (
    AlignedSpeedContext,
    SpeedResolution,
    effective_connection_state,
    resolve_speed,
)
from vibesensor.speed.speed_source_config import SpeedSourceConfig
from vibesensor.speed.speed_status import SpeedSourceStatusSnapshot

__all__ = ["SpeedSourceService"]

_GPS_MAX_POSITION_ERROR_M = 40.0
"""Largest horizontal error at which a 2D fix still gives a usable speed."""


class SpeedSourceService:
    """The selected speed source: its readings, its status and its settings.

    Settings updates swap the frozen config whole, so a reader that takes it once
    never sees half an update.
    """

    __slots__ = ("_config", "_gps_monitor", "_obd")

    def __init__(self, *, gps_monitor: GPSSpeedMonitor, obd: ObdService) -> None:
        self._gps_monitor = gps_monitor
        self._obd = obd
        self._config = SpeedSourceConfig()

    @property
    def selected_source(self) -> SpeedSourceKind:
        return self._config.speed_source

    @property
    def engine_rpm(self) -> float | None:
        """The current RPM read over OBD-II, when that source is selected."""
        return self._obd.engine_rpm if self._obd_selected else None

    @property
    def _obd_selected(self) -> bool:
        return self._config.speed_source is SpeedSourceKind.OBD2

    def apply_settings(self, config: SpeedSourceConfig) -> None:
        self._config = config
        self._obd.apply_settings(config)

    def resolve_speed(self) -> SpeedResolution:
        if self._obd_selected:
            return self._obd.resolve_speed()
        return self._resolve_gps(self._config, self._gps_monitor.state, time.monotonic())

    def speed_context_at(self, target_mono_s: float | None) -> AlignedSpeedContext:
        """The readings at one analysis window's time (``None``: the window has no known time)."""
        config = self._config
        gps_speed_mps = self._gps_monitor.speed_at(target_mono_s)
        if config.speed_source is SpeedSourceKind.OBD2:
            return AlignedSpeedContext(
                source="obd2",
                speed_mps=self._obd.speed_at(target_mono_s),
                gps_speed_mps=gps_speed_mps,
                engine_rpm=self._obd.engine_rpm_at(target_mono_s),
            )
        manual_mps = config.manual_speed_mps
        if config.manual_source_selected and manual_mps is not None:
            return AlignedSpeedContext("manual", manual_mps, gps_speed_mps)
        return AlignedSpeedContext("gps", gps_speed_mps, gps_speed_mps)

    def status_snapshot(self) -> SpeedSourceStatusSnapshot:
        return self._obd_source_status() if self._obd_selected else self._gps_source_status()

    def obd_status(self) -> ObdStatusSnapshot:
        return self._obd.status_snapshot()

    @staticmethod
    def _resolve_gps(config: SpeedSourceConfig, gps: GpsState, now_s: float) -> SpeedResolution:
        return resolve_speed(
            config,
            live_source="gps",
            connection_state=gps.connection_state,
            speed=gps.speed,
            now_s=now_s,
        )

    def _gps_source_status(self) -> SpeedSourceStatusSnapshot:
        config = self._config
        gps = self._gps_monitor.state
        now_s = time.monotonic()
        resolution = self._resolve_gps(config, gps, now_s)
        connection_state = effective_connection_state(
            gps.connection_state, speed=gps.speed, config=config, now_s=now_s
        )
        fix = gps.fix
        return SpeedSourceStatusSnapshot(
            gps_enabled=self._gps_monitor.enabled,
            connection_state=connection_state,
            device=gps.device,
            fix_wait_s=(
                None
                if gps.fix_wait_since_s is None
                else round(max(0.0, now_s - gps.fix_wait_since_s), 1)
            ),
            fix_mode=fix.mode,
            fix_dimension=_fix_dimension(fix.mode),
            speed_confidence=_gps_speed_confidence(fix.mode, fix.epx, fix.epy),
            epx_m=fix.epx,
            epy_m=fix.epy,
            epv_m=fix.epv,
            last_update_age_s=(
                None if gps.speed is None else round(now_s - gps.speed.monotonic_s, 2)
            ),
            raw_speed_kmh=None if gps.speed is None else round(gps.speed.value * MPS_TO_KMH, 2),
            effective_speed_kmh=_rounded_kmh(resolution),
            last_error=gps.last_error,
            reconnect_delay_s=(
                round(gps.reconnect_delay_s, 1) if connection_state == "disconnected" else None
            ),
            fallback_active=resolution.fallback_active,
            speed_source=resolution.source,
            stale_timeout_s=config.stale_timeout_s,
        )

    def _obd_source_status(self) -> SpeedSourceStatusSnapshot:
        resolution = self._obd.resolve_speed()
        obd = self._obd.status_snapshot()
        return SpeedSourceStatusSnapshot(
            gps_enabled=self._gps_monitor.enabled,
            connection_state=obd.connection_state,
            device=(
                f"{obd.device_name} ({obd.device_mac})"
                if obd.device_name and obd.device_mac
                else obd.device_name or obd.device_mac
            ),
            fix_wait_s=None,
            fix_mode=None,
            fix_dimension="none",
            speed_confidence="high" if obd.last_speed_kmh is not None else "low",
            epx_m=None,
            epy_m=None,
            epv_m=None,
            last_update_age_s=obd.last_sample_age_s,
            raw_speed_kmh=obd.last_speed_kmh,
            effective_speed_kmh=_rounded_kmh(resolution),
            last_error=obd.last_error,
            reconnect_delay_s=obd.reconnect_delay_s,
            fallback_active=resolution.fallback_active,
            speed_source=resolution.source,
            stale_timeout_s=self._config.stale_timeout_s,
        )


def _rounded_kmh(resolution: SpeedResolution) -> float | None:
    return None if resolution.speed_mps is None else round(resolution.speed_mps * MPS_TO_KMH, 2)


def _fix_dimension(mode: int | None) -> Literal["3d", "2d", "none"]:
    if mode is None or mode < 2:
        return "none"
    return "3d" if mode >= 3 else "2d"


def _gps_speed_confidence(
    mode: int | None, epx: float | None, epy: float | None
) -> Literal["low", "medium", "high"]:
    if mode is None or mode < 2:
        return "low"
    if mode >= 3:
        return "high"
    accurate = epx is not None and epy is not None and max(epx, epy) <= _GPS_MAX_POSITION_ERROR_M
    return "medium" if accurate else "low"
