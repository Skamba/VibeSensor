"""Rules of thumb over matched orders: diffuse excitation, aliases and lone sensors."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import replace

import numpy as np

from vibesensor.analysis.constants import ORDER_MIN_CONFIDENCE, ORDER_MIN_MATCH_POINTS
from vibesensor.analysis.math_utils import mean_or_zero, ramp
from vibesensor.analysis.orders.match_accumulator import MatchedWindows
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.domain.locations import is_wheel_location

_DIFFUSE_AMPLITUDE_DOMINANCE_RATIO = 2.0
_DIFFUSE_MATCH_RATE_RANGE_THRESHOLD = 0.15
_DIFFUSE_MIN_MEAN_RATE = 0.15
# Past each edge the penalty eases out instead of vanishing: amplitude
# ratio 2.0-3.0, match-rate range 0.15-0.30, mean match rate 0.15-0.05.
_DIFFUSE_AMPLITUDE_RAMP = 1.0
_DIFFUSE_MATCH_RATE_RANGE_RAMP = 0.15
_DIFFUSE_MEAN_RATE_RAMP = 0.10
_DIFFUSE_PENALTY_BASE = 0.85
_DIFFUSE_PENALTY_PER_SENSOR = 0.04
_DIFFUSE_PENALTY_FLOOR = 0.65
_HARMONIC_ALIAS_RATIO = 1.15
_ENGINE_ALIAS_SUPPRESSION = 0.60
# An engine order locked to a wheel order (estimated RPM, shared peaks) is
# that wheel's harmonic when a wheel order is at least twice as strong.
_WHEEL_LOCKED_ALIAS_MARGIN_DB = 6.0
# An engine order with no dominant location is demoted next to a wheel
# order about three times as strong at its corner. Peak levels from a
# speed sweep favour the slower-moving (lower) order by a few dB, so this
# margin is wider than the one for a locked engine order.
_SPREAD_ENGINE_ALIAS_MARGIN_DB = 9.0
_DOMINANT_SINGLE_LOCATION_BASE = 0.50
_DOMINANT_SINGLE_LOCATION_STEP = 0.15
_FALLBACK_SINGLE_LOCATION_BASE = 0.40
_FALLBACK_SINGLE_LOCATION_STEP = 0.10


def detect_diffuse_excitation(
    connected_locations: set[str],
    possible_by_location: dict[str, int],
    matched_by_location: dict[str, int],
    matches: MatchedWindows,
    *,
    min_match_points: int = ORDER_MIN_MATCH_POINTS,
) -> tuple[bool, float]:
    """Detect diffuse, non-localized excitation across multiple sensors.

    Returns whether the order is diffuse (similar match rates and amplitudes at
    every sensor that saw it) and the confidence factor for that. Past each
    edge of the test (amplitude ratio, match-rate range, mean match rate) the
    penalty eases out over a ramp rather than vanishing, so the flag is the
    full-penalty region and the factor can sit just under 1 outside it.
    """
    if len(connected_locations) < 2 or not possible_by_location:
        return False, 1.0
    loc_rates: list[float] = []
    loc_mean_amps: dict[str, float] = {}
    min_loc_points = max(3, min_match_points)
    for location in connected_locations:
        loc_possible = possible_by_location.get(location, 0)
        loc_matched = matched_by_location.get(location, 0)
        if loc_possible >= min_loc_points:
            loc_rates.append(loc_matched / max(1, loc_possible))
            at_location = np.array(
                [(name or "").strip() == location for name in matches.locations], dtype=np.bool_
            )
            loc_amps = matches.amp[at_location[matches.location] & (matches.amp > 0)].tolist()
            if loc_amps:
                loc_mean_amps[location] = mean_or_zero(loc_amps)
    if len(loc_rates) < 2:
        return False, 1.0
    rate_range = max(loc_rates) - min(loc_rates)
    mean_rate = mean_or_zero(loc_rates)
    amp_uniformity = 1.0
    if len(loc_mean_amps) >= 2:
        max_amp = max(loc_mean_amps.values())
        min_amp = min(loc_mean_amps.values())
        if min_amp > 0:
            amp_ratio = _DIFFUSE_AMPLITUDE_DOMINANCE_RATIO
            amp_uniformity = 1.0 - ramp(
                max_amp / min_amp, amp_ratio, amp_ratio + _DIFFUSE_AMPLITUDE_RAMP
            )
    range_limit = _DIFFUSE_MATCH_RATE_RANGE_THRESHOLD
    min_mean_rate = _DIFFUSE_MIN_MEAN_RATE
    diffuseness = (
        amp_uniformity
        * (1.0 - ramp(rate_range, range_limit, range_limit + _DIFFUSE_MATCH_RATE_RANGE_RAMP))
        * ramp(mean_rate, min_mean_rate - _DIFFUSE_MEAN_RATE_RAMP, min_mean_rate)
    )
    if diffuseness <= 0.0:
        return False, 1.0
    penalty = max(
        _DIFFUSE_PENALTY_FLOOR,
        _DIFFUSE_PENALTY_BASE - _DIFFUSE_PENALTY_PER_SENSOR * len(loc_rates),
    )
    return diffuseness >= 1.0, 1.0 - diffuseness * (1.0 - penalty)


# Brake judder is a wheel order heard only while braking (``brake_attribution``).
_WHEEL_ORDER_SOURCES = frozenset({VibrationSource.WHEEL_TIRE, VibrationSource.BRAKES})


def suppress_engine_aliases(
    findings: Sequence[Finding],
    *,
    wheel_locked_engine_keys: frozenset[str] = frozenset(),
    min_confidence: float = ORDER_MIN_CONFIDENCE,
) -> list[Finding]:
    """Suppress engine findings likely to be aliases of stronger wheel findings.

    A brake finding counts as a wheel finding here: it is a wheel order.

    Engine findings whose ranking score is at least as high as the best wheel
    finding are kept intact — a better ranking score indicates superior
    frequency tracking, meaning the engine hypothesis is a better physical
    explanation than the coincidentally close wheel harmonic.

    *wheel_locked_engine_keys* name engine orders placed by RPM estimated from
    speed and gear that land on a wheel order's peaks: such an order has no
    frequency of its own, it is a fixed multiple of the wheel's. When a wheel
    order is clearly louder than it (an engine fault does not excite the
    wheel's own orders, and the wheel order it coincides with is as loud as it
    is), it is that wheel's harmonic and is suppressed whatever the ranking and
    confidence say: those are built under different location rules (a wheel
    order is penalised for spreading into the cabin, an engine zone is not).

    The same holds for an engine order spread over the car (no dominant
    location): scoring exempts it from the spread and diffuse penalties a wheel
    order takes, because an engine is diagnosed as a zone, so neither its
    confidence nor its ranking score can be weighed against a wheel order with
    a dominant corner. When that wheel order is clearly louder than it at the
    wheel's own corner (in the windows both matched), the wheel is the
    vibration and the engine tone the whole car shares is suppressed.
    """
    wheels = [finding for finding in findings if finding.suspected_source in _WHEEL_ORDER_SOURCES]
    best_wheel_conf = max((finding.effective_confidence for finding in wheels), default=0.0)
    best_wheel_ranking = max((finding.ranking_score for finding in wheels), default=0.0)
    located_wheels = [finding for finding in wheels if not finding.weak_spatial_separation]

    def is_alias(finding: Finding) -> bool:
        if finding.suspected_source is not VibrationSource.ENGINE or best_wheel_conf <= 0:
            return False
        if finding.finding_key in wheel_locked_engine_keys and any(
            _level_at_wheel_corner_db(wheel, finding) >= _WHEEL_LOCKED_ALIAS_MARGIN_DB
            for wheel in wheels
        ):
            return True
        if finding.weak_spatial_separation and any(
            _level_at_wheel_corner_db(wheel, finding) >= _SPREAD_ENGINE_ALIAS_MARGIN_DB
            for wheel in located_wheels
        ):
            return True
        return (
            finding.ranking_score < best_wheel_ranking
            and finding.effective_confidence <= best_wheel_conf * _HARMONIC_ALIAS_RATIO
        )

    kept = [
        _scaled(finding, _ENGINE_ALIAS_SUPPRESSION) if is_alias(finding) else finding
        for finding in findings
    ]
    kept.sort(key=lambda finding: finding.ranking_score, reverse=True)
    return [finding for finding in kept if finding.effective_confidence >= min_confidence][:5]


def _scaled(finding: Finding, factor: float) -> Finding:
    return replace(
        finding,
        confidence=finding.effective_confidence * factor,
        ranking_score=finding.ranking_score * factor,
    )


def _level_at_wheel_corner_db(wheel: Finding, other: Finding) -> float:
    """dB by which *wheel* exceeds *other* at the wheel's strongest corner (-inf if unknown)."""
    location = (
        wheel.location.strongest_location
        if wheel.location is not None
        else wheel.strongest_location
    )
    excess_db = wheel.level_over_db(other, location=location) if location else None
    return -math.inf if excess_db is None else excess_db


def apply_localization_override(
    *,
    suspected_source: VibrationSource,
    per_location_dominant: bool,
    unique_match_locations: set[str],
    connected_locations: set[str],
    matched: int,
    no_wheel_override: bool,
    localization_confidence: float,
    weak_spatial_separation: bool,
    min_match_points: int = ORDER_MIN_MATCH_POINTS,
) -> tuple[float, bool, bool]:
    """Adjust localization confidence when only one connected sensor matched.

    Returns the localization confidence, whether the hotspot is weakly
    separated, and whether that verdict was declared here from the
    per-location evidence. A declared verdict stands at any dominance, so
    scoring must not ease the hotspot's own weak-separation penalty back in
    past its dominance edge.
    """
    wheel_sensor_count = sum(1 for location in connected_locations if is_wheel_location(location))
    if (
        suspected_source == VibrationSource.WHEEL_TIRE
        and per_location_dominant
        and wheel_sensor_count >= 4
        and not no_wheel_override
    ):
        localization_confidence = min(
            1.0,
            _DOMINANT_SINGLE_LOCATION_BASE
            + _DOMINANT_SINGLE_LOCATION_STEP * (wheel_sensor_count - 1),
        )
        return localization_confidence, False, True
    if (
        suspected_source == VibrationSource.DRIVELINE
        and per_location_dominant
        and wheel_sensor_count >= 4
        and matched >= min_match_points
    ):
        return localization_confidence, True, True
    if (
        suspected_source == VibrationSource.WHEEL_TIRE
        and per_location_dominant
        and len(unique_match_locations) == 1
        and len(connected_locations) >= 2
        and not no_wheel_override
    ):
        localization_confidence = min(
            1.0,
            _DOMINANT_SINGLE_LOCATION_BASE
            + _DOMINANT_SINGLE_LOCATION_STEP * (len(connected_locations) - 1),
        )
        return localization_confidence, False, True
    if (
        suspected_source == VibrationSource.WHEEL_TIRE
        and len(unique_match_locations) == 1
        and len(connected_locations) >= 2
        and matched >= min_match_points
        and not no_wheel_override
    ):
        localization_confidence = max(
            localization_confidence,
            min(
                1.0,
                _FALLBACK_SINGLE_LOCATION_BASE
                + _FALLBACK_SINGLE_LOCATION_STEP * (len(connected_locations) - 1),
            ),
        )
        return localization_confidence, False, True
    return localization_confidence, weak_spatial_separation, False
