"""How vehicle speed is obtained: GPS, OBD-II, or typed in by hand."""

from __future__ import annotations

from enum import StrEnum

__all__ = ["SpeedSourceKind"]


class SpeedSourceKind(StrEnum):
    """How vehicle speed is acquired."""

    GPS = "gps"
    OBD2 = "obd2"
    MANUAL = "manual"
