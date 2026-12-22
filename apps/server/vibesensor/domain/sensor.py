"""Sensor identity."""

from __future__ import annotations

from typing import Final

__all__ = ["normalize_sensor_id"]

_SENSOR_ID_HEX_LEN: Final[int] = 12
_HEX_DIGITS: Final[frozenset[str]] = frozenset("0123456789abcdef")


def normalize_sensor_id(sensor_id: str) -> str:
    """Normalize a sensor MAC / hex string to canonical 12-char lowercase hex.

    Accepts raw hex (``"AABBCCDDEEFF"``) or colon-separated
    (``"AA:BB:CC:DD:EE:FF"``) formats.
    """
    compact = sensor_id.replace(":", "").strip().lower()
    # Checked character by character: bytes.fromhex would skip inner spaces.
    if len(compact) != _SENSOR_ID_HEX_LEN or not all(c in _HEX_DIGITS for c in compact):
        raise ValueError("sensor_id must be 12 hex chars")
    return compact
