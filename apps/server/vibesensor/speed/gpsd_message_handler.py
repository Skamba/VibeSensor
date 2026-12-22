"""Parsing of the gpsd messages the server uses: receiver changes and TPV reports."""

from __future__ import annotations

import math
from dataclasses import dataclass

from vibesensor.common.json_types import JsonObject
from vibesensor.common.type_checks import NUMERIC_TYPES

__all__ = ["NO_FIX", "GpsdReceivers", "TpvReport", "classify_gpsd_message"]


@dataclass(frozen=True, slots=True)
class GpsdReceivers:
    """The receivers gpsd reports: a DEVICES list, or one DEVICE change.

    gpsd greets every client with its VERSION and, once watching, a DEVICES
    list, even when no receiver is plugged in; only a listed device means a
    receiver is there. A hot-plugged receiver arrives as a DEVICE message and
    one unplugged as a DEVICE message with ``"activated": 0``.
    """

    added: tuple[str, ...]
    removed: tuple[str, ...] = ()
    replaces_all: bool = False
    """A DEVICES list names every receiver: anything not in it is gone."""


@dataclass(frozen=True, slots=True)
class TpvReport:
    """The fields used from a TPV (time-position-velocity) message."""

    mode: int | None = None
    speed: float | None = None
    epx: float | None = None
    epy: float | None = None
    epv: float | None = None
    device: str | None = None

    @property
    def has_fix(self) -> bool:
        return self.mode is not None and self.mode >= 2


NO_FIX = TpvReport()


def classify_gpsd_message(payload: JsonObject) -> GpsdReceivers | TpvReport | None:
    """Parse one gpsd message; ``None`` for the classes not used (VERSION, WATCH, SKY, ...)."""
    match payload.get("class"):
        case "DEVICES":
            return _receiver_list(payload)
        case "DEVICE":
            return _receiver_change(payload)
        case "TPV":
            mode = payload.get("mode")
            return TpvReport(
                mode=mode if isinstance(mode, int) and not isinstance(mode, bool) else None,
                speed=_finite_float(payload.get("speed")),
                epx=_error_estimate(payload.get("epx")),
                epy=_error_estimate(payload.get("epy")),
                epv=_error_estimate(payload.get("epv")),
                device=_non_empty_text(payload.get("device")),
            )
    return None


def _receiver_list(payload: JsonObject) -> GpsdReceivers | None:
    devices = payload.get("devices")
    if not isinstance(devices, list):
        return None
    paths = [_non_empty_text(item.get("path")) for item in devices if isinstance(item, dict)]
    return GpsdReceivers(added=tuple(path for path in paths if path), replaces_all=True)


def _receiver_change(payload: JsonObject) -> GpsdReceivers | None:
    path = _non_empty_text(payload.get("path"))
    if path is None:
        return None
    activated = payload.get("activated")
    if activated == 0 and not isinstance(activated, bool):
        return GpsdReceivers(added=(), removed=(path,))
    return GpsdReceivers(added=(path,))


def _finite_float(value: object) -> float | None:
    if isinstance(value, NUMERIC_TYPES) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _error_estimate(value: object) -> float | None:
    number = _finite_float(value)
    return number if number is not None and number >= 0 else None


def _non_empty_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
