"""The speed-source settings: which source the user wants and its fallback."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Literal, NotRequired, TypedDict

from vibesensor.common.type_checks import NUMERIC_TYPES
from vibesensor.common.units import KMH_TO_MPS
from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.domain.speed_source import SpeedSourceKind

__all__ = [
    "ResolvedSpeedSource",
    "SpeedSourceConfig",
    "SpeedSourcePayload",
    "SpeedSourceUpdatePayload",
    "speed_typed_in",
]

type ResolvedSpeedSource = Literal["gps", "obd2", "manual", "fallback_manual", "none"]


def speed_typed_in(source: str | None) -> bool:
    """The speed was entered by hand, not measured live: every sample carries the set value."""
    return source in ("manual", "fallback_manual")


class SpeedSourceUpdatePayload(TypedDict, total=False):
    speedSource: SpeedSourceKind
    manualSpeedKph: float | None
    staleTimeoutS: float
    obdDeviceMac: str | None
    obdDeviceName: str | None


class SpeedSourcePayload(TypedDict):
    speedSource: SpeedSourceKind
    # Whether the user picked ``speedSource``; absent in files saved before it existed.
    speedSourceChosen: NotRequired[bool]
    manualSpeedKph: float | None
    staleTimeoutS: float
    obdDeviceMac: NotRequired[str | None]
    obdDeviceName: NotRequired[str | None]


def _parse_manual_speed(value: object) -> float | None:
    """Return a positive, finite float speed (≤500 km/h) or None."""
    if isinstance(value, NUMERIC_TYPES) and not isinstance(value, bool):
        speed = float(value)
        if math.isfinite(speed) and 0 < speed <= 500:
            return speed
    return None


def _parse_stale_timeout(value: object) -> float:
    """Return a stale-timeout value clamped to [3, 120], default 10."""
    if isinstance(value, NUMERIC_TYPES):
        return max(3.0, min(120.0, float(value)))
    return 10.0


def _parse_speed_source(value: object) -> SpeedSourceKind:
    try:
        return SpeedSourceKind(str(value))
    except ValueError:
        return SpeedSourceKind.GPS


def _parse_obd_device_mac(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return normalize_sensor_id(value.strip())
    except ValueError:
        return None


def _parse_obd_device_name(value: object) -> str | None:
    return (value.strip()[:128] or None) if isinstance(value, str) else None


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

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> SpeedSourceConfig:
        """Read stored settings; an unusable value falls back to its default."""
        speed_source = _parse_speed_source(data.get("speedSource"))
        chosen = data.get("speedSourceChosen")
        return cls(
            speed_source=speed_source,
            manual_speed_kph=_parse_manual_speed(data.get("manualSpeedKph")),
            stale_timeout_s=_parse_stale_timeout(data.get("staleTimeoutS")),
            obd_device_mac=_parse_obd_device_mac(data.get("obdDeviceMac")),
            obd_device_name=_parse_obd_device_name(data.get("obdDeviceName")),
            # Older files did not record the choice; only GPS, the default, could be unchosen.
            speed_source_chosen=(
                chosen if isinstance(chosen, bool) else speed_source is not SpeedSourceKind.GPS
            ),
        )._with_preferred_source()

    def updated(self, data: SpeedSourceUpdatePayload) -> SpeedSourceConfig:
        """Return the settings after a settings-API update, which sends only what changes."""
        config = self
        speed_source = data.get("speedSource")
        if speed_source is not None:
            config = replace(
                config,
                speed_source=_parse_speed_source(speed_source),
                speed_source_chosen=True,
            )
        if "manualSpeedKph" in data:
            config = replace(config, manual_speed_kph=_parse_manual_speed(data["manualSpeedKph"]))
        stale_timeout = data.get("staleTimeoutS")
        if stale_timeout is not None:
            config = replace(config, stale_timeout_s=_parse_stale_timeout(stale_timeout))
        if "obdDeviceMac" in data:
            config = replace(config, obd_device_mac=_parse_obd_device_mac(data["obdDeviceMac"]))
        if "obdDeviceName" in data:
            config = replace(config, obd_device_name=_parse_obd_device_name(data["obdDeviceName"]))
        if config.obd_device_mac is None:
            config = replace(config, obd_device_name=None)
        config = config._with_preferred_source()
        if config.manual_source_selected and config.manual_speed_kph is None:
            raise ValueError("SpeedSourceConfig with speed_source=MANUAL requires manual_speed_kph")
        return config

    def to_dict(self) -> SpeedSourcePayload:
        """Serialize this speed source config to a plain dict for JSON persistence."""
        payload: SpeedSourcePayload = {
            "speedSource": self.speed_source,
            "speedSourceChosen": self.speed_source_chosen,
            "manualSpeedKph": self.manual_speed_kph,
            "staleTimeoutS": self.stale_timeout_s,
        }
        if self.obd_device_mac is not None:
            payload["obdDeviceMac"] = self.obd_device_mac
        if self.obd_device_name is not None:
            payload["obdDeviceName"] = self.obd_device_name
        return payload

    def _with_preferred_source(self) -> SpeedSourceConfig:
        if self.speed_source_chosen:
            return self
        paired = self.obd_device_mac is not None
        return replace(self, speed_source=SpeedSourceKind.OBD2 if paired else SpeedSourceKind.GPS)
