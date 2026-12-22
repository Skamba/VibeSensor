"""Where a finding's vibration is strongest, and how clearly it stands out there."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

__all__ = ["LocationHotspot"]


@dataclass(frozen=True, slots=True)
class LocationHotspot:
    """Where vibration evidence is spatially concentrated."""

    strongest_location: str = ""
    dominance_ratio: float | None = None
    localization_confidence: float | None = None
    weak_spatial_separation: bool = False
    ambiguous: bool = False
    alternative_locations: tuple[str, ...] = ()
    location_count: int | None = None

    WEAK_SPATIAL_BASELINE: ClassVar[float] = 1.2

    @staticmethod
    def weak_spatial_threshold(location_count: int | None) -> float:
        """Return the adaptive dominance threshold for weak separation."""
        baseline = LocationHotspot.WEAK_SPATIAL_BASELINE
        if location_count is None:
            return baseline
        n_locations = max(2, int(location_count))
        return baseline * (1.0 + (0.1 * (n_locations - 2)))

    @staticmethod
    def compute_confidence(
        *,
        dominance_ratio: float,
        location_count: int,
        total_samples: int,
    ) -> float:
        """Compute localization confidence from spatial evidence metrics."""
        dominance_component = max(0.0, min(1.0, (dominance_ratio - 1.0) / 0.5))
        location_component = 1.0 / max(1.0, 1.0 + (max(0, location_count - 1) * 0.15))
        sample_component = min(1.0, max(0.0, total_samples / 10.0))
        confidence = dominance_component * location_component * (0.6 + 0.4 * sample_component)
        return max(0.05, min(1.0, confidence))

    @property
    def supporting_locations(self) -> tuple[str, ...]:
        """Alternative locations excluding the primary location."""
        primary = self.strongest_location.strip()
        supporting: list[str] = []
        for candidate in self.alternative_locations:
            location = str(candidate).strip()
            if not location or location == primary or location in supporting:
                continue
            supporting.append(location)
        return tuple(supporting)
