"""The stored settings of one sensor."""

from __future__ import annotations

import msgspec

__all__ = ["SensorConfig"]


class SensorConfig(msgspec.Struct, kw_only=True, frozen=True):
    """A sensor's assigned name and location code (``""`` for none)."""

    name: str = ""
    location_code: str = ""
