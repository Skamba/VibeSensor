"""Score a matched order and state it as a finding."""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import log1p

import numpy as np

from vibesensor.analysis.constants import MEMS_NOISE_FLOOR_G, SNR_LOG_DIVISOR
from vibesensor.analysis.location_analysis import locate_order
from vibesensor.analysis.orders.heuristics import (
    apply_localization_override,
    detect_diffuse_excitation,
)
from vibesensor.analysis.orders.match_accumulator import MatchedWindows, OrderMatchAccumulator
from vibesensor.analysis.orders.physics import OrderHypothesis, order_label
from vibesensor.analysis.orders.statistics import (
    compute_amplitude_and_error_stats,
    compute_matched_speed_phase_evidence,
    compute_order_confidence,
    compute_phase_stats,
)
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_evidence import FindingEvidence
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.dsp.vibration_strength import vibration_strength_db_scalar


@dataclass(frozen=True)
class OrderScoringContext:
    """What scoring a matched order reads besides the match itself."""

    effective_match_rate: float
    focused_speed_band: str | None
    per_location_dominant: bool
    min_match_rate: float
    constancy: float
    steadiness: float
    connected_locations: set[str]
    wheel_shared_fraction: float = 0.0


def _at_tracked_levels(match: OrderMatchAccumulator) -> tuple[MatchedWindows, frozenset[str]]:
    """The matched windows, each at its sensor's tracked level of the order, and the quiet sensors.

    A window's ranked peak is the order plus whatever else sits in its band
    (the road's wheel-hop hump under a wheel order in town); the tracked level
    is the order's own (``TrackedCells.sensor_levels``), so it places the
    order between sensors. A sensor that hears the order (``heard_locations``)
    but whose reads do not stand out of their scatter (a line under the
    wheel-hop hump) is placed by its read all the same
    (``SensorOrderLevel.read_g``). A sensor that does not hear it is quiet:
    its read is the floor's scatter, and it ranks below every sensor that
    hears the order. The peaks' own amplitudes, and no quiet sensor, where
    no sensor's level stands out, or a matched sensor has no level.
    """
    levels = {
        level.location: level.level_g
        or (level.read_g if level.location in match.heard_locations else 0.0)
        for level in match.sensor_levels
    }
    windows = match.matches
    if not any(level.level_g for level in match.sensor_levels) or not {
        windows.locations[code] for code in np.unique(windows.location).tolist()
    } <= set(levels):
        return windows, frozenset()
    level_of = np.array([levels.get(location, 0.0) for location in windows.locations])
    return (
        replace(windows, amp=level_of[windows.location]),
        frozenset(location for location, level in levels.items() if level <= 0),
    )


def score_order_finding(
    hypothesis: OrderHypothesis,
    match: OrderMatchAccumulator,
    *,
    context: OrderScoringContext,
) -> Finding:
    """The finding of one matched hypothesis: its confidence, location and ranking."""
    per_phase_confidence, phases_with_evidence, phase_evidence = compute_phase_stats(
        match.has_phases,
        match.possible_by_phase,
        match.matched_by_phase,
        min_match_rate=context.min_match_rate,
    )
    evidence = match.evidence
    mean_amp, mean_floor, mean_rel_err, corr_val, corr = compute_amplitude_and_error_stats(
        evidence, constant_speed=context.constancy >= 1.0
    )

    windows, quiet_locations = _at_tracked_levels(match)
    location = locate_order(
        windows,
        speed_bin=context.focused_speed_band,
        connected_locations=context.connected_locations,
        suspected_source=hypothesis.suspected_source,
        quiet_locations=quiet_locations,
    )
    hotspot = location.hotspot if location is not None else None
    dominance_ratio = hotspot.dominance_ratio if hotspot is not None else None
    no_wheel_sensors = location is not None and location.no_wheel_sensors
    localization_confidence, weak_spatial_separation, declared = apply_localization_override(
        suspected_source=hypothesis.suspected_source,
        per_location_dominant=context.per_location_dominant,
        unique_match_locations=match.unique_match_locations,
        connected_locations=context.connected_locations,
        matched=match.matched,
        no_wheel_override=no_wheel_sensors,
        localization_confidence=(
            hotspot.localization_confidence or 0.05 if hotspot is not None else 0.05
        ),
        weak_spatial_separation=hotspot.weak_spatial_separation if hotspot is not None else True,
    )
    # A declared verdict stands at any dominance.
    weak_separation_edge = (
        location.weak_spatial_threshold if location is not None and not declared else None
    )
    if hotspot is not None:
        hotspot = replace(
            hotspot,
            localization_confidence=localization_confidence,
            weak_spatial_separation=weak_spatial_separation,
        )

    error_denominator = 0.25 * match.compliance
    error_score = max(0.0, 1.0 - min(1.0, mean_rel_err / error_denominator))
    snr_score = min(1.0, log1p(mean_amp / max(MEMS_NOISE_FLOOR_G, mean_floor)) / SNR_LOG_DIVISOR)
    absolute_strength_db = vibration_strength_db_scalar(
        peak_band_rms_amp_g=mean_amp,
        floor_amp_g=max(MEMS_NOISE_FLOOR_G, mean_floor),
    )

    diffuse_excitation, diffuse_penalty = detect_diffuse_excitation(
        context.connected_locations,
        match.possible_by_location,
        match.matched_by_location,
        match.matches,
    )
    zone_source = hypothesis.suspected_source in (
        VibrationSource.ENGINE,
        VibrationSource.DRIVELINE,
    )
    effective_diffuse_penalty = 1.0 if zone_source else diffuse_penalty
    confidence = compute_order_confidence(
        effective_match_rate=context.effective_match_rate,
        min_match_rate=context.min_match_rate,
        error_score=error_score,
        corr_val=corr_val,
        snr_score=snr_score,
        absolute_strength_db=absolute_strength_db,
        localization_confidence=localization_confidence,
        weak_spatial_separation=weak_spatial_separation,
        dominance_ratio=dominance_ratio,
        weak_separation_edge=weak_separation_edge,
        constancy=context.constancy,
        steadiness=context.steadiness,
        matched=len(evidence),
        corroboration=match.corroboration,
        phase_evidence=phase_evidence,
        diffuse_penalty=effective_diffuse_penalty,
        n_connected_locations=len(context.connected_locations),
        no_wheel_sensors=no_wheel_sensors,
        path_compliance=match.compliance,
        zone_source=zone_source and not context.per_location_dominant,
        zone_match_rate=context.effective_match_rate * match.heard_share,
        wheel_shared_fraction=context.wheel_shared_fraction,
        run_match_rate=match.heard_match_rate,
    )

    phases = compute_matched_speed_phase_evidence(
        match.matches,
        evidence,
        focused_speed_band=context.focused_speed_band,
        hotspot_speed_band=location.speed_range if location is not None else "",
    )
    return Finding(
        finding_id="F_ORDER",
        finding_key=hypothesis.key,
        suspected_source=hypothesis.suspected_source,
        confidence=confidence,
        order=order_label(hypothesis.order, hypothesis.order_label_base),
        strongest_location=location.display_location if location is not None else None,
        strongest_speed_band=phases.strongest_speed_band,
        dominant_phase=phases.dominant_phase,
        ranking_score=(
            context.effective_match_rate
            * log1p(mean_amp / max(MEMS_NOISE_FLOOR_G, mean_floor))
            * error_score
        ),
        dominance_ratio=dominance_ratio,
        diffuse_excitation=diffuse_excitation,
        weak_spatial_separation=weak_spatial_separation,
        vibration_strength_db=absolute_strength_db,
        cruise_fraction=phases.cruise_fraction,
        phases_detected=phases.phases_detected,
        matched_points=match.matches.observations(),
        sensor_levels=match.sensor_levels,
        evidence=FindingEvidence(
            match_rate=context.effective_match_rate,
            global_match_rate=match.match_rate,
            focused_speed_band=context.focused_speed_band,
            mean_relative_error=mean_rel_err,
            mean_noise_floor_db=vibration_strength_db_scalar(
                peak_band_rms_amp_g=max(MEMS_NOISE_FLOOR_G, mean_floor),
                floor_amp_g=MEMS_NOISE_FLOOR_G,
            ),
            possible_samples=match.possible,
            matched_samples=match.matched,
            frequency_correlation=corr or 0.0,
            phases_with_evidence=phases_with_evidence,
            phase_confidences=tuple(sorted((per_phase_confidence or {}).items())),
            vibration_strength_db=absolute_strength_db,
        ),
        location=hotspot,
    )
