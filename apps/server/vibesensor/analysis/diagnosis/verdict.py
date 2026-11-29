"""The verdict, its confidence level, and the weak reasons that cap it."""

from __future__ import annotations

from collections.abc import Sequence

from vibesensor.analysis.constants import LIGHT_STRENGTH_MAX_DB
from vibesensor.analysis.diagnosis.order_evidence import matched_speed_range
from vibesensor.analysis.diagnosis.zones import spread
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import ConfidenceLevel, DiagnosisVerdict, VibrationSource
from vibesensor.summary.diagnosis_contracts import SpeedDependenceValue, SpeedSpanValue

_INTERMITTENT_PRESENCE = 0.5

_NARROW_SPEED_KMH = 10.0

_MAX_WEAK_REASONS = 2

# Never Strong with these: a vibration under the moderate strength band is no
# "go fix it" (it may be a healthy car's residual), and a cause felt about as
# strongly at several sensors is not pinned to the part a Strong level names.
# Nor is a cause felt strongest at a sensor that turned on its fixing: a loose
# fixing rattles and rings, so its amplitude says little about the part.
HEDGES = frozenset({"faint", "spread_across_locations", "loose_mount"})

# Too few sensors to compare locations: always said, never cut off, and a
# wheel or brake fault (whose Strong level names a corner or an axle) is never
# Strong with one.
SENSOR_REASONS = frozenset({"single_sensor", "single_wheel_sensor"})

CORNER_SOURCES = frozenset({VibrationSource.WHEEL_TIRE, VibrationSource.BRAKES})


def at_most_moderate(level: ConfidenceLevel) -> ConfidenceLevel:
    return ConfidenceLevel.MODERATE if level is ConfidenceLevel.STRONG else level


def verdict_of(candidate: Finding | None) -> DiagnosisVerdict:
    """Fault for a Strong/Moderate candidate, weak evidence for a Weak one, else no fault.

    A Weak candidate that is also faint (below the moderate strength band) is not
    a significant vibration, so the run reads as no fault. So is a faint
    wheel/tire order no corner stands out in: every wheel keeps some imbalance
    after balancing, and on a healthy car that residual is felt about evenly at
    every corner.
    """
    if candidate is None:
        return DiagnosisVerdict.NO_FAULT
    faint = is_faint(candidate)
    residual = (
        faint
        and candidate.suspected_source is VibrationSource.WHEEL_TIRE
        and candidate.weak_spatial_separation
    )
    if candidate.confidence_level is not ConfidenceLevel.WEAK and not residual:
        return DiagnosisVerdict.FAULT
    if faint:
        return DiagnosisVerdict.NO_FAULT
    return DiagnosisVerdict.WEAK_EVIDENCE


def is_faint(finding: Finding) -> bool:
    """Below the moderate strength band: a level a healthy car also has."""
    strength = finding.vibration_strength_db
    return strength is not None and strength < LIGHT_STRENGTH_MAX_DB


def weak_reasons_for(
    candidate: Finding | None,
    presence: float | None,
    *,
    zone: str | None,
    sensor_count: int,
    wheels: frozenset[str],
    manual_speed: bool,
    loose: bool,
) -> list[str]:
    if candidate is None:
        return []
    # A hand-entered speed comes first: the order match holds only at that speed.
    reasons: list[str] = ["manual_speed"] if manual_speed else []
    if loose:
        reasons.append("loose_mount")
    source = candidate.suspected_source
    if sensor_count < 2:
        # One sensor compares nothing, so nothing can be spread across locations.
        reasons.append("single_sensor")
    else:
        if source in CORNER_SOURCES and len(wheels) == 1:
            reasons.append("single_wheel_sensor")
        if spread(candidate, zone, wheels):
            reasons.append("spread_across_locations")
    if speed_span(*matched_speed_range(candidate)) == "narrow":
        reasons.append("narrow_speed_range")
    if presence is not None and presence < _INTERMITTENT_PRESENCE:
        reasons.append("intermittent")
    strength = candidate.vibration_strength_db
    if strength is not None and strength < LIGHT_STRENGTH_MAX_DB:
        reasons.append("faint")
    return reasons


def speed_span(speed_min: float | None, speed_max: float | None) -> SpeedSpanValue | None:
    """Whether the matched speeds span a range or stay around one speed."""
    if speed_min is None or speed_max is None:
        return None
    return "narrow" if speed_max - speed_min < _NARROW_SPEED_KMH else "range"


def kept_weak_reasons(reasons: Sequence[str]) -> list[str]:
    """The first reasons, always with the one saying too few sensors were used."""
    kept = list(reasons[:_MAX_WEAK_REASONS])
    missing = [reason for reason in reasons if reason in SENSOR_REASONS and reason not in kept]
    return [*kept[: _MAX_WEAK_REASONS - len(missing)], *missing]


def contradicts_coast_test(
    candidate: Finding | None,
    speed_dependence: SpeedDependenceValue | None,
) -> bool:
    if candidate is None or speed_dependence is None:
        return False
    is_engine = candidate.suspected_source is VibrationSource.ENGINE
    road_source = candidate.suspected_source in (
        VibrationSource.WHEEL_TIRE,
        VibrationSource.DRIVELINE,
    )
    return (is_engine and speed_dependence == "vehicle_speed") or (
        road_source and speed_dependence == "engine_speed"
    )
