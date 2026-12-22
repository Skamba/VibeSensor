"""The live speed-source status shown in Settings and used by capture readiness."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from vibesensor.speed.speed_source_config import ResolvedSpeedSource

__all__ = ["SpeedSourceStatusSnapshot"]


@dataclass(frozen=True, slots=True)
class SpeedSourceStatusSnapshot:
    """Status of the selected live speed source (GPS or OBD-II)."""

    gps_enabled: bool
    connection_state: str
    device: str | None
    """The GPS receiver gpsd reads (its device path) or the OBD adapter; ``None`` without one."""
    fix_wait_s: float | None
    """How long the receiver has been waiting for a fix; ``None`` with a fix or no receiver."""
    fix_mode: int | None
    fix_dimension: Literal["3d", "2d", "none"]
    speed_confidence: Literal["low", "medium", "high"]
    epx_m: float | None
    epy_m: float | None
    epv_m: float | None
    last_update_age_s: float | None
    raw_speed_kmh: float | None
    effective_speed_kmh: float | None
    last_error: str | None
    reconnect_delay_s: float | None
    fallback_active: bool
    speed_source: ResolvedSpeedSource
    stale_timeout_s: float
