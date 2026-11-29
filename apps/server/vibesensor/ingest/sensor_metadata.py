"""The runtime display name of a sensor: what it advertises, or a default."""

from __future__ import annotations

__all__ = ["default_sensor_name", "sanitize_sensor_name"]


def sanitize_sensor_name(name: str) -> str:
    """Strip control chars and enforce the 32-byte display name cap."""

    clean = "".join(c for c in name if (o := ord(c)) >= 0x20 and o != 0x7F)
    clean = clean.strip()
    if not clean:
        return ""

    encoded = clean.encode("utf-8", errors="ignore")
    if len(encoded) <= 32:
        return clean
    return encoded[:32].decode("utf-8", errors="ignore")


def default_sensor_name(sensor_id: str) -> str:
    """The name of a sensor that advertises none."""

    return f"sensor-{sensor_id[-4:]}"
