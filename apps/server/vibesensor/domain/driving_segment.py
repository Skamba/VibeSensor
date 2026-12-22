"""Driving phases, and the segments of a run they divide it into."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

__all__ = ["DrivingPhase", "DrivingSegment"]


class DrivingPhase(StrEnum):
    """Canonical driving-phase labels."""

    IDLE = "idle"
    ACCELERATION = "acceleration"
    CRUISE = "cruise"
    DECELERATION = "deceleration"
    # Slowing too fast for a car coasting in gear: on the brakes.
    BRAKING = "braking"
    COAST_DOWN = "coast_down"
    SPEED_UNKNOWN = "speed_unknown"


@dataclass(frozen=True, slots=True)
class DrivingSegment:
    """One contiguous stretch of a driving phase; ``None`` times where no sample has one."""

    phase: DrivingPhase
    start_idx: int
    end_idx: int  # inclusive
    start_t_s: float | None = None
    end_t_s: float | None = None
    speed_min_kmh: float | None = None
    speed_max_kmh: float | None = None
    sample_count: int = 0
