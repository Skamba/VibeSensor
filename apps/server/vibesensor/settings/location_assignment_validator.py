"""Location-assignment validation for the sensor settings, and its errors."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

__all__ = [
    "AssignedLocation",
    "LocationAssignmentValidator",
    "LocationConflictError",
    "UnknownLocationError",
]


class UnknownLocationError(ValueError):
    """The location code is not one a sensor can be assigned to."""


class LocationConflictError(ValueError):
    """The location is already assigned to another sensor."""


@dataclass(frozen=True, slots=True)
class AssignedLocation:
    """A location code currently claimed by one sensor."""

    owner_id: str
    owner_name: str
    location_code: str


class LocationAssignmentValidator:
    """Normalize location codes and reject duplicate assignments."""

    __slots__ = ("_max_utf8_bytes",)

    def __init__(self, *, max_utf8_bytes: int = 64) -> None:
        self._max_utf8_bytes = max_utf8_bytes

    def normalize(self, location: str) -> str:
        """Trim a location string and cap it to the stored UTF-8 byte budget."""

        clean = location.strip()
        encoded = clean.encode("utf-8", errors="ignore")
        if len(encoded) <= self._max_utf8_bytes:
            return clean
        return encoded[: self._max_utf8_bytes].decode("utf-8", errors="ignore")

    def validate_assignment(
        self,
        *,
        owner_id: str,
        location_code: str,
        assigned_locations: Iterable[AssignedLocation],
    ) -> None:
        """Raise when *location_code* is already assigned to a different owner."""

        if not location_code:
            return
        for assigned in assigned_locations:
            if assigned.owner_id == owner_id or assigned.location_code != location_code:
                continue
            conflict_name = assigned.owner_name or assigned.owner_id
            raise LocationConflictError(
                f"Location '{location_code}' already assigned to {conflict_name}",
            )
