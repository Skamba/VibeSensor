"""Diagnostic finding aggregate plus small speed-band helpers."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from statistics import median
from typing import TYPE_CHECKING, ClassVar

from vibesensor.domain.finding_evidence import FindingEvidence
from vibesensor.domain.finding_types import ConfidenceLevel, FindingKind, VibrationSource

if TYPE_CHECKING:
    from vibesensor.domain.location_hotspot import LocationHotspot
    from vibesensor.domain.order_match import OrderMatchObservation, SensorOrderLevel

__all__ = ["Finding", "speed_band_sort_key", "speed_bin_label", "workshop_order_code"]

# An engine order's finding key (``EngineOrder.key``): ``engine_3x``, ``engine_1_5x``.
_ENGINE_ORDER_KEY = re.compile(r"engine_(?P<whole>\d+)(?:_(?P<fraction>\d))?x")
_ROAD_ORDER_CODES: dict[str, str] = {
    "wheel_1x": "T1",
    "wheel_2x": "T2",
    "driveshaft_1x": "P1",
    "driveshaft_2x": "P2",
}


def workshop_order_code(key: str) -> str | None:
    """The workshop label of an order key (T1/T2 tire, P1/P2 propshaft, E<m> engine).

    An engine order's key names its multiple: ``engine_3x`` is E3,
    ``engine_1_5x`` E1.5. ``None`` for a key that is not an order.
    """
    key = key.strip().lower()
    if (code := _ROAD_ORDER_CODES.get(key)) is not None:
        return code
    engine = _ENGINE_ORDER_KEY.fullmatch(key)
    if engine is None:
        return None
    fraction = engine["fraction"]
    return f"E{engine['whole']}" + (f".{fraction}" if fraction else "")


def speed_bin_label(kmh: float, bin_width: int = 10) -> str:
    """Return a human-readable speed-bin label like ``'80-90 km/h'``."""
    if not math.isfinite(kmh) or kmh < 0:
        kmh = 0.0
    low = int(kmh // bin_width) * bin_width
    return f"{low}-{low + bin_width} km/h"


def speed_band_sort_key(label: str) -> int:
    """Return an integer sort key from a label like ``'80-90 km/h'``."""
    head = label.split(" ", 1)[0]
    parts = head.split("-", 1)
    try:
        return int(parts[0])
    except (ValueError, IndexError):
        return 0


@dataclass(frozen=True, slots=True)
class Finding:
    """Diagnostic conclusion or cause candidate from analysis."""

    finding_id: str = ""
    finding_key: str = ""
    suspected_source: VibrationSource = VibrationSource.UNKNOWN
    confidence: float | None = None
    frequency_hz: float | None = None
    order: str = ""
    severity: str = ""
    strongest_location: str | None = None
    strongest_speed_band: str | None = None
    peak_classification: str = ""
    kind: FindingKind = FindingKind.DIAGNOSTIC
    dominant_phase: str | None = None

    ranking_score: float = 0.0
    dominance_ratio: float | None = None
    diffuse_excitation: bool = False
    weak_spatial_separation: bool = False
    vibration_strength_db: float | None = None
    cruise_fraction: float = 0.0
    phases_detected: tuple[str, ...] = ()
    matched_points: tuple[OrderMatchObservation, ...] = ()
    # The order's own level at every sensor that has spectra (strongest first).
    sensor_levels: tuple[SensorOrderLevel, ...] = ()

    evidence: FindingEvidence | None = None
    location: LocationHotspot | None = None
    # Every order label heard of this source, on the finding chosen to stand for it.
    signatures: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.confidence is not None and not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"Finding.confidence must be in [0, 1], got {self.confidence}")
        if not (0.0 <= self.cruise_fraction <= 1.0):
            raise ValueError(
                f"Finding.cruise_fraction must be in [0, 1], got {self.cruise_fraction}"
            )
        if not math.isfinite(self.ranking_score):
            raise ValueError(f"Finding.ranking_score must be finite, got {self.ranking_score}")

    _MIN_SURFACING_CONFIDENCE: ClassVar[float] = 0.25
    _QUANTISE_STEP: ClassVar[float] = 0.02
    _PLACEHOLDER_SOURCES: ClassVar[frozenset[VibrationSource]] = frozenset(
        {VibrationSource.UNKNOWN_RESONANCE, VibrationSource.UNKNOWN},
    )
    _UNKNOWN_LOCATIONS: ClassVar[frozenset[str]] = frozenset(
        {"", "unknown", "not available", "n/a"},
    )

    @property
    def is_reference(self) -> bool:
        """Whether this is a reference-data finding (``REF_*``)."""
        return self.kind is FindingKind.REFERENCE

    @property
    def is_informational(self) -> bool:
        return self.kind is FindingKind.INFORMATIONAL

    @property
    def is_diagnostic(self) -> bool:
        return self.kind is FindingKind.DIAGNOSTIC

    @property
    def effective_confidence(self) -> float:
        """Confidence normalised for computation (``None`` → ``0.0``)."""
        return float(self.confidence) if self.confidence is not None else 0.0

    @property
    def is_actionable(self) -> bool:
        """Whether this finding identifies a meaningful mechanical component."""
        if self.suspected_source not in self._PLACEHOLDER_SOURCES:
            return True
        location = (self.strongest_location or "").strip().lower()
        return location not in self._UNKNOWN_LOCATIONS

    @property
    def strongest_sensor(self) -> str | None:
        """The one location it is strongest at; ``strongest_location`` names both of a near tie."""
        hotspot = self.location
        return (hotspot.strongest_location if hotspot else None) or self.strongest_location

    @property
    def should_surface(self) -> bool:
        """Whether this finding should appear in user-facing report output."""
        return self.is_diagnostic and self.effective_confidence >= self._MIN_SURFACING_CONFIDENCE

    @property
    def rank_key(self) -> tuple[float, float]:
        """Deterministic sort key for stable finding ordering."""
        step = self._QUANTISE_STEP
        quantised = round(self.effective_confidence / step) * step
        return (quantised, self.ranking_score)

    CONFIDENCE_HIGH_THRESHOLD: ClassVar[float] = 0.70
    CONFIDENCE_MEDIUM_THRESHOLD: ClassVar[float] = 0.40

    @staticmethod
    def classify_confidence(conf_0_to_1: float) -> ConfidenceLevel:
        """Strong >= 0.70, Moderate >= 0.40, else Weak."""
        conf = float(conf_0_to_1) if math.isfinite(conf_0_to_1) else 0.0
        if conf >= Finding.CONFIDENCE_HIGH_THRESHOLD:
            return ConfidenceLevel.STRONG
        if conf >= Finding.CONFIDENCE_MEDIUM_THRESHOLD:
            return ConfidenceLevel.MODERATE
        return ConfidenceLevel.WEAK

    @property
    def confidence_level(self) -> ConfidenceLevel:
        """Action-defined confidence level shown to users (never a percentage)."""
        return self.classify_confidence(self.effective_confidence)

    @property
    def order_code(self) -> str | None:
        """Workshop order label (T1/T2 tire, P1/P2 propshaft, E<m> engine), if order-tracked."""
        return workshop_order_code(self.finding_key)

    @property
    def phase_adjusted_score(self) -> float:
        """Phase-aware ranking score used for top-cause selection."""
        cf = self.cruise_fraction
        return self.effective_confidence * (0.85 + 0.15 * cf)

    _MIN_SHARED_WINDOWS: ClassVar[int] = 4

    def level_over_db(self, other: Finding, *, location: str | None = None) -> float | None:
        """Median dB by which this order's peak exceeds *other*'s in the windows both matched.

        Matched points are paired by sensor location and time, so both amplitudes
        come from the same spectrum: road-noise matches either order picked up
        elsewhere in the run do not dilute the comparison. A window where neither
        order is heard pairs two floor-level noise peaks and says nothing about
        which order dominates, so it does not count either. With *location*, only
        that sensor's windows count. ``None`` when fewer than
        ``_MIN_SHARED_WINDOWS`` windows are shared.
        """
        own: dict[tuple[str, float | None], OrderMatchObservation] = {
            (point.location, point.t_s): point
            for point in self.matched_points
            if point.t_s is not None
            and point.amp > 0
            and (location is None or point.location == location)
        }
        levels = [
            20.0 * math.log10(mine.amp / point.amp)
            for point in other.matched_points
            if point.amp > 0
            and (mine := own.get((point.location, point.t_s))) is not None
            and (mine.heard or point.heard)
        ]
        return median(levels) if len(levels) >= self._MIN_SHARED_WINDOWS else None
