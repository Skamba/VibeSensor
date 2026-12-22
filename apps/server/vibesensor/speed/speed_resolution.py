"""Which speed counts now: the live source, or the speed the user typed in."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

from vibesensor.speed.speed_source_config import ResolvedSpeedSource, SpeedSourceConfig
from vibesensor.speed.timed_observation import TimedValue

__all__ = [
    "AlignedSpeedContext",
    "SpeedResolution",
    "effective_connection_state",
    "resolve_speed",
]


class SpeedResolution(NamedTuple):
    """The speed in use and where it comes from."""

    speed_mps: float | None
    source: ResolvedSpeedSource

    @property
    def fallback_active(self) -> bool:
        """Whether the manual speed stands in for a stale live source."""
        return self.source == "fallback_manual"


@dataclass(frozen=True, slots=True)
class AlignedSpeedContext:
    """The speed and engine readings that belong to one analysis window's time.

    Each value is ``None`` when its source gave no reading near that time. A
    manual fallback speed is no measurement of the window, so it is not used here.
    """

    source: ResolvedSpeedSource
    speed_mps: float | None
    gps_speed_mps: float | None
    engine_rpm: float | None = None
    """RPM read over OBD-II."""


def resolve_speed(
    config: SpeedSourceConfig,
    *,
    live_source: ResolvedSpeedSource,
    connection_state: str,
    speed: TimedValue | None,
    now_s: float,
) -> SpeedResolution:
    """Resolve the speed in use from the live source's last reading and state."""
    manual_mps = config.manual_speed_mps
    if config.manual_source_selected and manual_mps is not None:
        return SpeedResolution(manual_mps, "manual")
    if speed is not None and not _is_stale(speed, config, now_s):
        return SpeedResolution(speed.value, live_source)
    # A source that is off or still making its first connection has not failed yet.
    live_source_lost = speed is not None or connection_state in ("connected", "disconnected")
    if live_source_lost and manual_mps is not None:
        return SpeedResolution(manual_mps, "fallback_manual")
    return SpeedResolution(None, "none")


def effective_connection_state(
    connection_state: str,
    *,
    speed: TimedValue | None,
    config: SpeedSourceConfig,
    now_s: float,
) -> str:
    """*connection_state*, or ``"stale"`` when connected without a recent speed."""
    if connection_state == "connected" and (speed is None or _is_stale(speed, config, now_s)):
        return "stale"
    return connection_state


def _is_stale(speed: TimedValue, config: SpeedSourceConfig, now_s: float) -> bool:
    return now_s - speed.monotonic_s > config.stale_timeout_s
