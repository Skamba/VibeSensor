"""Domain value objects for vibration strength measurement results."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["StrengthPeak"]


# ---------------------------------------------------------------------------
# StrengthPeak
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StrengthPeak:
    """A single identified vibration peak."""

    hz: float = 0.0
    amp: float = 0.0
    vibration_strength_db: float | None = None
    strength_bucket: str | None = None
    # The floor of the spectrum around the peak, which it stands out from (g).
    local_floor_amp_g: float | None = None

    @property
    def is_valid(self) -> bool:
        return self.hz > 0.0 and self.amp > 0.0
