"""An order's confidence, and the speed, phase and amplitude statistics behind it."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np

from vibesensor.analysis.constants import (
    CONFIDENCE_CEILING,
    CONFIDENCE_FLOOR,
    LIGHT_STRENGTH_MAX_DB,
    NEGLIGIBLE_STRENGTH_MAX_DB,
    ORDER_MIN_MATCH_POINTS,
    WHEEL_ALIAS_SHARED_PEAK_FRACTION,
)
from vibesensor.analysis.math_utils import corr_abs_clamped, mean_or_zero, ramp
from vibesensor.analysis.orders.match_accumulator import MatchedWindows
from vibesensor.analysis.speed_profile_helpers import strongest_speed_band
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.domain.order_match import moving_speed_range

SINGLE_SENSOR_CONFIDENCE_SCALE = 0.85
DUAL_SENSOR_CONFIDENCE_SCALE = 0.92
CONFIDENCE_BASE = 0.10
MATCH_WEIGHT = 0.35
ERROR_WEIGHT = 0.20
CORRELATION_WEIGHT = 0.10
SNR_WEIGHT = 0.20
CORRELATION_MAX_SHIFT = 0.05
CORRELATION_COMPLIANCE_FACTOR = 0.10
# Just below Moderate (0.40): an order at road-noise level, or one heard in
# barely enough windows to count, is at most Weak.
WEAK_CONFIDENCE_CAP = 0.39
# Ramps over the band edges (docs/metrics.md, "Confidence levels"): the cap
# lifts over 8–12 dB, the light penalty eases out over 16–19 dB.
NEGLIGIBLE_STRENGTH_RAMP_DB = 4.0
LIGHT_STRENGTH_PENALTY = 0.80
LIGHT_STRENGTH_RAMP_DB = 3.0
LOCALIZATION_BASE = 0.70
LOCALIZATION_SPREAD = 0.30
WEAK_SEPARATION_DOMINANCE_THRESHOLD = 1.5
WEAK_SEPARATION_STRONG_PENALTY = 0.90
WEAK_SEPARATION_UNIFORM_DOMINANCE = 1.05
WEAK_SEPARATION_UNIFORM_PENALTY = 0.70
WEAK_SEPARATION_MILD_PENALTY = 0.80
# The spread penalties ease out over the next 0.10 / 0.15 of dominance past
# each edge (uniform -> mild from 1.05, mild -> none from the location
# count's weak-separation threshold, mild -> strong from 1.5 without wheel
# sensors), so a dominance a hair over an edge moves the score a little.
WEAK_SEPARATION_UNIFORM_RAMP = 0.10
WEAK_SEPARATION_EDGE_RAMP = 0.15
# What a wheel order at a clearly dominant corner earns with four sensors.
ZONE_LOCALIZATION_CONFIDENCE = 0.69
# Share of windows with the order heard, at the sensors that hear it. Road
# noise sitting on the order's frequency by chance does not count, so a
# tone heard for under 40 % of the drive is not established evidence
# however exactly a measured speed tracks it.
ZONE_MIN_MATCH_RATE = 0.40
# The zone credit's evidence terms ramp in over the step above each
# minimum: heard rate 0.40-0.50, error score 0.50-0.60.
ZONE_MATCH_RATE_RAMP = 0.10
# Half-width of the zone credit's ramp around 16 dB (13–19 dB).
ZONE_STRENGTH_RAMP_DB = 3.0
ZONE_MIN_ERROR_SCORE = 0.50
ZONE_ERROR_SCORE_RAMP = 0.10
# The credit fades out over the 0.10 of shared peaks below a wheel order's alias.
ZONE_WHEEL_ALIAS_RAMP = 0.10
# An order heard in just enough windows to count is at most Weak; the cap
# lifts over the next 0.15 of effective match rate.
PRESENCE_RAMP = 0.15
CONSTANT_SPEED_PENALTY = 0.75
STEADY_SPEED_PENALTY = 0.82
SAMPLE_SATURATION_COUNT = 20
SAMPLE_WEIGHT_BASE = 0.70
SAMPLE_WEIGHT_RANGE = 0.30
CORROBORATING_THREE_BONUS = 1.08
CORROBORATING_TWO_BONUS = 1.04
PHASES_THREE_BONUS = 1.06
PHASES_TWO_BONUS = 1.03
# A phase counts for the phase bonus in full from 0.10 over the minimum
# match rate, and a little just over it.
PHASE_RATE_RAMP = 0.10
# With one or two sensors a localisation claim is discounted, fully from
# localisation 0.30 and easing in from the 0.05 floor.
FEW_SENSOR_SCALE_FROM_LOCALIZATION = 0.05
FEW_SENSOR_SCALE_FULL_LOCALIZATION = 0.30


def compute_order_confidence(
    *,
    effective_match_rate: float,
    min_match_rate: float,
    error_score: float,
    corr_val: float,
    snr_score: float,
    absolute_strength_db: float,
    localization_confidence: float,
    weak_spatial_separation: bool,
    dominance_ratio: float | None,
    constancy: float,
    steadiness: float,
    matched: int,
    corroboration: float,
    phase_evidence: float,
    diffuse_penalty: float,
    n_connected_locations: int,
    weak_separation_edge: float | None = None,
    no_wheel_sensors: bool = False,
    path_compliance: float = 1.0,
    zone_source: bool = False,
    zone_match_rate: float = 0.0,
    wheel_shared_fraction: float = 0.0,
    run_match_rate: float | None = None,
) -> float:
    """Compute calibrated confidence for an order-tracking finding.

    ``zone_source`` marks an engine/driveline order not pinned to one sensor by
    its per-location match rates. Those sources are diagnosed as a zone, so a
    missing dominant corner is expected: as the source evidence itself becomes
    established (see ``_zone_credit``), the zone counts as clearly located, like
    a wheel order at a clearly dominant corner, and the weak-separation penalty
    lifts. Otherwise (wheel orders, or poorly matched zone orders) the
    corner-dominance terms apply unchanged.

    *weak_separation_edge* is the dominance at which the hotspot stopped
    counting as weakly separated (``OrderLocation``); the spread
    penalty eases out past it instead of vanishing there. *constancy* and
    *steadiness* (0 to 1, ``speed_constancy`` / ``speed_steadiness``) grade how
    close the drive came to one speed. *corroboration* and *phase_evidence* are
    graded counts (``OrderMatchAccumulator.corroboration``,
    ``compute_phase_stats``): a sensor or phase just over its bar counts a
    little, not fully. *run_match_rate* is the order's heard rate over the run,
    before any rescue to its best speed band or location (default: the
    effective rate); the presence cap reads it.

    Every term ramps rather than steps, so a small change of any input moves
    the score a little ("Confidence levels" in docs/metrics.md). Only the
    number of connected sensors stays a step.
    """
    weakness = _spatial_weakness(weak_spatial_separation, dominance_ratio, weak_separation_edge)
    zone_credit = _zone_credit(
        zone_source=zone_source,
        zone_match_rate=zone_match_rate,
        error_score=error_score,
        wheel_shared_fraction=wheel_shared_fraction,
        absolute_strength_db=absolute_strength_db,
        corroboration=corroboration,
    )
    localization_confidence += (
        weakness * zone_credit * max(0.0, ZONE_LOCALIZATION_CONFIDENCE - localization_confidence)
    )
    corr_shift = max(
        0.0,
        min(
            CORRELATION_MAX_SHIFT,
            CORRELATION_COMPLIANCE_FACTOR * (path_compliance - 1.0),
        ),
    )
    match_weight = MATCH_WEIGHT + corr_shift
    # At one speed the predicted frequency barely moves, so correlating it with
    # the matched one measures noise.
    corr_weight = (CORRELATION_WEIGHT - corr_shift) * (1.0 - constancy)
    confidence = (
        CONFIDENCE_BASE
        + (match_weight * effective_match_rate)
        + (ERROR_WEIGHT * error_score)
        + (corr_weight * corr_val)
        + (SNR_WEIGHT * snr_score)
    )
    strength_cap = _strength_cap(absolute_strength_db)
    confidence = min(confidence * _light_strength_factor(absolute_strength_db), strength_cap)
    confidence *= LOCALIZATION_BASE + (
        LOCALIZATION_SPREAD * max(0.0, min(1.0, localization_confidence))
    )
    spread = _spread_penalty(dominance_ratio, no_wheel_sensors=no_wheel_sensors)
    # An established zone needs no dominant corner: its credit lifts the penalty.
    spread += zone_credit * (1.0 - spread)
    confidence *= 1.0 - weakness * (1.0 - spread)
    confidence *= min(
        1.0 - (1.0 - STEADY_SPEED_PENALTY) * steadiness,
        1.0 - (1.0 - CONSTANT_SPEED_PENALTY) * constancy,
    )
    sample_factor = min(1.0, matched / SAMPLE_SATURATION_COUNT)
    confidence = confidence * (SAMPLE_WEIGHT_BASE + SAMPLE_WEIGHT_RANGE * sample_factor)
    confidence *= _count_bonus(corroboration, CORROBORATING_TWO_BONUS, CORROBORATING_THREE_BONUS)
    confidence *= _count_bonus(phase_evidence, PHASES_TWO_BONUS, PHASES_THREE_BONUS)
    confidence *= diffuse_penalty
    confidence *= _few_sensor_scale(n_connected_locations, localization_confidence)
    # Again after the bonuses, so corroboration/phase bonuses cannot lift a
    # noise-level order over the cap and past a louder order of another source.
    presence_rate = effective_match_rate if run_match_rate is None else run_match_rate
    confidence = min(confidence, strength_cap, _presence_cap(presence_rate, min_match_rate))
    return max(CONFIDENCE_FLOOR, min(CONFIDENCE_CEILING, confidence))


def _count_bonus(count: float, two_bonus: float, three_bonus: float) -> float:
    """The corroboration or phase bonus for a graded *count*: none at 1, *two_bonus* at 2,
    *three_bonus* from 3, linear in between."""
    return (
        1.0
        + (two_bonus - 1.0) * max(0.0, min(1.0, count - 1.0))
        + (three_bonus - two_bonus) * max(0.0, min(1.0, count - 2.0))
    )


def _strength_cap(absolute_strength_db: float) -> float:
    """The most a finding this strong may score: at most Weak under 8 dB, lifting above."""
    cap = WEAK_CONFIDENCE_CAP
    lifted = ramp(
        absolute_strength_db,
        NEGLIGIBLE_STRENGTH_MAX_DB,
        NEGLIGIBLE_STRENGTH_MAX_DB + NEGLIGIBLE_STRENGTH_RAMP_DB,
    )
    return cap + lifted * (CONFIDENCE_CEILING - cap)


def _presence_cap(match_rate: float, min_match_rate: float) -> float:
    """The most an order heard this often over the run may score: at most Weak up to the minimum.

    The cap lifts over the next ``PRESENCE_RAMP`` of match rate, so passing the
    minimum adds a Weak finding rather than a Strong one. An order under the
    minimum exists only when rescued by its best speed band or location
    (``compute_effective_match_rate``); it is heard less often than "just
    often enough", so it stays at most Weak. Judged on the rescued rate
    instead, the score fell from Strong to Weak as the run-wide rate rose past
    the minimum.
    """
    cap = WEAK_CONFIDENCE_CAP
    lifted = ramp(match_rate, min_match_rate, min_match_rate + PRESENCE_RAMP)
    return cap + lifted * (CONFIDENCE_CEILING - cap)


def _light_strength_factor(absolute_strength_db: float) -> float:
    """Penalty for a light vibration (under 16 dB), easing out over the next few dB."""
    penalty = LIGHT_STRENGTH_PENALTY
    return penalty + (1.0 - penalty) * ramp(
        absolute_strength_db,
        LIGHT_STRENGTH_MAX_DB,
        LIGHT_STRENGTH_MAX_DB + LIGHT_STRENGTH_RAMP_DB,
    )


def _spatial_weakness(
    weak_spatial_separation: bool,
    dominance_ratio: float | None,
    weak_separation_edge: float | None,
) -> float:
    """How fully the weak-separation terms apply, 0 to 1.

    1 for a weakly separated hotspot; past the dominance edge where it stops
    counting as weak, fading to 0 over ``WEAK_SEPARATION_EDGE_RAMP``. A hotspot
    declared separated by other evidence has no edge and takes none.
    """
    if weak_spatial_separation:
        return 1.0
    if weak_separation_edge is None or dominance_ratio is None:
        return 0.0
    return 1.0 - ramp(
        dominance_ratio,
        weak_separation_edge,
        weak_separation_edge + WEAK_SEPARATION_EDGE_RAMP,
    )


def _spread_penalty(dominance_ratio: float | None, *, no_wheel_sensors: bool) -> float:
    """Weak-separation penalty: 0.70 when uniform (dominance < 1.05), 0.80 above.

    Without wheel sensors a clear cabin hotspot (dominance 1.5 and up) takes
    0.90. Each step eases in over the dominance just past its edge.
    """
    if dominance_ratio is None:
        return WEAK_SEPARATION_MILD_PENALTY
    uniform_dominance = WEAK_SEPARATION_UNIFORM_DOMINANCE
    penalty = WEAK_SEPARATION_UNIFORM_PENALTY + (
        WEAK_SEPARATION_MILD_PENALTY - WEAK_SEPARATION_UNIFORM_PENALTY
    ) * ramp(
        dominance_ratio,
        uniform_dominance,
        uniform_dominance + WEAK_SEPARATION_UNIFORM_RAMP,
    )
    if no_wheel_sensors:
        threshold = WEAK_SEPARATION_DOMINANCE_THRESHOLD
        penalty += (WEAK_SEPARATION_STRONG_PENALTY - WEAK_SEPARATION_MILD_PENALTY) * ramp(
            dominance_ratio,
            threshold,
            threshold + WEAK_SEPARATION_EDGE_RAMP,
        )
    return penalty


def _few_sensor_scale(n_connected_locations: int, localization_confidence: float) -> float:
    """Discount a localisation claim made with one or two sensors."""
    if n_connected_locations <= 1:
        scale = SINGLE_SENSOR_CONFIDENCE_SCALE
    elif n_connected_locations == 2:
        scale = DUAL_SENSOR_CONFIDENCE_SCALE
    else:
        return 1.0
    return 1.0 - (1.0 - scale) * ramp(
        localization_confidence,
        FEW_SENSOR_SCALE_FROM_LOCALIZATION,
        FEW_SENSOR_SCALE_FULL_LOCALIZATION,
    )


def _zone_credit(
    *,
    zone_source: bool,
    zone_match_rate: float,
    error_score: float,
    wheel_shared_fraction: float,
    absolute_strength_db: float,
    corroboration: float,
) -> float:
    """How far a zone-source order stands on its own evidence, 0 to 1.

    Needs the order heard at more than one sensor: it grows with the second
    sensor's share of the heard windows (*corroboration*, 1 to 2), with how
    often it is heard (*zone_match_rate*, 0.40-0.50), how closely it is on
    frequency (*error_score*, 0.50-0.60), how little of it is a wheel order's
    peaks (*wheel_shared_fraction*, full under 0.40, none from 0.50) and its
    strength (13-19 dB). Road noise near an engine/driveline order is faint
    and patchy, so it fails this and keeps the corner-dominance penalties
    ("Confidence levels" in docs/metrics.md).
    """
    if not zone_source:
        return 0.0
    return (
        max(0.0, min(1.0, corroboration - 1.0))
        * ramp(
            zone_match_rate,
            ZONE_MIN_MATCH_RATE,
            ZONE_MIN_MATCH_RATE + ZONE_MATCH_RATE_RAMP,
        )
        * ramp(
            error_score,
            ZONE_MIN_ERROR_SCORE,
            ZONE_MIN_ERROR_SCORE + ZONE_ERROR_SCORE_RAMP,
        )
        * (
            1.0
            - ramp(
                wheel_shared_fraction,
                WHEEL_ALIAS_SHARED_PEAK_FRACTION - ZONE_WHEEL_ALIAS_RAMP,
                WHEEL_ALIAS_SHARED_PEAK_FRACTION,
            )
        )
        * ramp(
            absolute_strength_db,
            LIGHT_STRENGTH_MAX_DB - ZONE_STRENGTH_RAMP_DB,
            LIGHT_STRENGTH_MAX_DB + ZONE_STRENGTH_RAMP_DB,
        )
    )


# Transient phases: a match there weighs less on the speed band than one at a
# cruise, and they make up the onset evidence. Braking is slowing down too.
_PHASE_ONSET_RELEVANT: frozenset[str] = frozenset(
    {
        DrivingPhase.ACCELERATION.value,
        DrivingPhase.DECELERATION.value,
        DrivingPhase.BRAKING.value,
        DrivingPhase.COAST_DOWN.value,
    },
)


@dataclass(frozen=True, slots=True)
class OrderPhaseEvidence:
    """Typed speed/phase evidence derived from matched order observations."""

    strongest_speed_band: str | None
    cruise_fraction: float
    phases_detected: tuple[str, ...]
    dominant_phase: str | None


def compute_matched_speed_phase_evidence(
    matches: MatchedWindows,
    evidence: MatchedWindows,
    *,
    focused_speed_band: str | None,
    hotspot_speed_band: str,
) -> OrderPhaseEvidence:
    """Derive speed-profile and phase-evidence from the matched windows.

    Where the order shakes hardest comes from its *evidence* (the heard matches,
    ``OrderMatchAccumulator.evidence``), by amplitude over each window's floor:
    a floor-level match the matcher landed on in road noise says nothing about
    the order's level, and road noise grows with speed on its own. Only speeds
    inside the range it was heard across count (``moving_speed_range``, as the
    report states that range), so a few matches at its edge cannot name it. The
    phases come from every match.
    """
    cruise_value = DrivingPhase.CRUISE.value
    heard = matches.heard if matches.heard.any() else np.ones(len(matches), dtype=np.bool_)
    heard_speeds = matches.speed_kmh[heard]
    heard_range = moving_speed_range(np.sort(heard_speeds[heard_speeds > 0]).tolist())
    phase_names = [str(phase or "") for phase in matches.phases]
    phase_weight = np.array(
        [
            3.0 if name == cruise_value else 0.3 if name in _PHASE_ONSET_RELEVANT else 1.0
            for name in phase_names
        ]
    )
    speed = evidence.speed_kmh
    inside = ~np.isnan(speed)
    if heard_range is not None:
        inside &= (heard_range[0] <= speed) & (speed <= heard_range[1])
    speed_points = list(
        zip(
            speed[inside].tolist(),
            (evidence.amp - evidence.floor)[inside].tolist(),
            strict=True,
        )
    )
    speed_phase_weights = phase_weight[evidence.phase[inside]].tolist()

    speed_band = (
        strongest_speed_band(
            speed_points, only_band=focused_speed_band, weights=speed_phase_weights
        )
        or hotspot_speed_band
        or focused_speed_band
    )

    # Each named phase's matches, in the order the phases first match.
    codes, first, counts = np.unique(matches.phase, return_index=True, return_counts=True)
    in_order = np.argsort(first, kind="stable")
    by_phase = [
        (phase_names[code], count)
        for code, count in zip(codes[in_order].tolist(), counts[in_order].tolist(), strict=True)
        if phase_names[code]
    ]
    named = sum(count for _phase, count in by_phase)
    cruise_matched = sum(count for phase, count in by_phase if phase == cruise_value)
    cruise_fraction = cruise_matched / named if named else 0.0
    phases_detected = tuple(sorted(phase for phase, _count in by_phase))
    dominant_phase: str | None = None
    onset = [(phase, count) for phase, count in by_phase if phase in _PHASE_ONSET_RELEVANT]
    onset_matched = sum(count for _phase, count in onset)
    if onset_matched and onset_matched >= max(2, len(matches) // 2):
        top_phase, top_count = max(onset, key=lambda item: item[1])
        if top_count / len(matches) >= 0.50:
            dominant_phase = top_phase

    return OrderPhaseEvidence(
        speed_band or None,
        cruise_fraction,
        phases_detected,
        dominant_phase,
    )


def compute_phase_stats(
    has_phases: bool,
    possible_by_phase: dict[str, int],
    matched_by_phase: dict[str, int],
    *,
    min_match_rate: float,
    min_match_points: int = ORDER_MIN_MATCH_POINTS,
) -> tuple[dict[str, float] | None, int, float]:
    """Per-phase match rates, the phases with sufficient evidence, and that count graded.

    A phase has evidence with at least *min_match_points* matches at
    *min_match_rate* or more. The graded count (for the phase bonus) counts a
    phase in full only from ``PHASE_RATE_RAMP`` over the minimum rate, and a
    little just over it. Braking counts as one phase with deceleration: both
    are slowing down, and splitting the spectra by how the car slowed may not
    add a phase bonus.
    """
    if not has_phases or not possible_by_phase:
        return None, 0, 0.0
    per_phase_confidence: dict[str, float] = {}
    possible_by_group: Counter[str] = Counter()
    matched_by_group: Counter[str] = Counter()
    for phase_key, phase_possible in possible_by_phase.items():
        phase_matched = matched_by_phase.get(phase_key, 0)
        per_phase_confidence[phase_key] = phase_matched / max(1, phase_possible)
        group = (
            DrivingPhase.DECELERATION.value
            if phase_key == DrivingPhase.BRAKING.value
            else phase_key
        )
        possible_by_group[group] += phase_possible
        matched_by_group[group] += phase_matched
    rates = [
        matched_by_group[group] / max(1, possible)
        for group, possible in possible_by_group.items()
        if matched_by_group[group] >= min_match_points
    ]
    return (
        per_phase_confidence,
        sum(1 for rate in rates if rate >= min_match_rate),
        sum(ramp(rate, min_match_rate, min_match_rate + PHASE_RATE_RAMP) for rate in rates),
    )


def compute_amplitude_and_error_stats(
    evidence: MatchedWindows,
    *,
    constant_speed: bool,
) -> tuple[float, float, float, float, float | None]:
    """Amplitude, floor, relative-error and correlation statistics of the matched windows."""
    mean_amp = mean_or_zero(evidence.amp.tolist())
    mean_floor = mean_or_zero(evidence.floor.tolist())
    mean_rel_err = mean_or_zero(evidence.rel_error.tolist()) if len(evidence) else 1.0
    corr = (
        corr_abs_clamped(evidence.predicted_hz.tolist(), evidence.matched_hz.tolist())
        if len(evidence) >= 3 and not constant_speed
        else None
    )
    corr_val = corr if corr is not None else 0.0
    return mean_amp, mean_floor, mean_rel_err, corr_val, corr
