"""The speed-source settings: which source the user wants and its fallback."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal, TypedDict, Unpack

from vibesensor.common.units import KMH_TO_MPS
from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.domain.speed_source import SpeedSourceKind

__all__ = ["ResolvedSpeedSource", "SpeedSourceChanges", "SpeedSourceConfig", "speed_typed_in"]

type ResolvedSpeedSource = Literal["gps", "obd2", "manual", "fallback_manual", "none"]


def speed_typed_in(source: str | None) -> bool:
    """The speed was entered by hand, not measured live: every sample carries the set value."""
    return source in ("manual", "fallback_manual")


class SpeedSourceChanges(TypedDict, total=False):
    """The settings one update changes; the others stay as they are."""

    speed_source: SpeedSourceKind
    manual_speed_kph: float | None
    stale_timeout_s: float
    obd_device_mac: str | None
    obd_device_name: str | None


@dataclass(frozen=True, slots=True)
class SpeedSourceConfig:
    """Speed source settings (GPS, OBD2, or manual) with fallback policy.

    Until the user picks a source (``speed_source_chosen``), a paired OBD-II
    adapter is preferred over GPS: it gives speed and measured RPM. A choice the
    user made is never overridden.
    """

    speed_source: SpeedSourceKind = SpeedSourceKind.GPS
    manual_speed_kph: float | None = None
    stale_timeout_s: float = 10.0
    obd_device_mac: str | None = None
    obd_device_name: str | None = None
    speed_source_chosen: bool = False

    @property
    def manual_source_selected(self) -> bool:
        return self.speed_source is SpeedSourceKind.MANUAL

    @property
    def manual_speed_mps(self) -> float | None:
        return None if self.manual_speed_kph is None else self.manual_speed_kph * KMH_TO_MPS

    def updated(self, **changes: Unpack[SpeedSourceChanges]) -> SpeedSourceConfig:
        """Return the settings with *changes* applied; ``ValueError`` for manual without a speed."""
        config = replace(self, **changes)
        if "speed_source" in changes:
            config = replace(config, speed_source_chosen=True)
        config = config.normalized()
        if config.manual_source_selected and config.manual_speed_kph is None:
            raise ValueError("SpeedSourceConfig with speed_source=MANUAL requires manual_speed_kph")
        return config

    def normalized(self) -> SpeedSourceConfig:
        """Drop or clamp values out of range and prefer a paired adapter to GPS."""
        speed = self.manual_speed_kph
        mac = _usable_mac(self.obd_device_mac)
        source = self.speed_source
        if not self.speed_source_chosen:
            source = SpeedSourceKind.GPS if mac is None else SpeedSourceKind.OBD2
        return replace(
            self,
            speed_source=source,
            manual_speed_kph=speed if speed is not None and 0 < speed <= 500 else None,
            stale_timeout_s=max(3.0, min(120.0, self.stale_timeout_s)),
            obd_device_mac=mac,
            obd_device_name=((self.obd_device_name or "").strip()[:128] or None) if mac else None,
        )


def _usable_mac(value: str | None) -> str | None:
    try:
        return normalize_sensor_id(value or "")
    except ValueError:
        return None
