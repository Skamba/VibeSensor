"""Order-finding scoring and confidence assembly over matched observations."""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import log1p

import numpy as np

from vibesensor.analysis.constants import MEMS_NOISE_FLOOR_G, SNR_LOG_DIVISOR
from vibesensor.analysis.location_analysis import summarize_order_match_locations
from vibesensor.analysis.location_scoring import LocationAnalysisResult
from vibesensor.analysis.orders.heuristics import (
    apply_localization_override,
    detect_diffuse_excitation,
)
from vibesensor.analysis.orders.matching import MatchedWindows, OrderMatchAccumulator
from vibesensor.analysis.orders.physics import OrderHypothesis
from vibesensor.analysis.orders.statistics import (
    compute_amplitude_and_error_stats,
    compute_order_confidence,
    compute_phase_stats,
)
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.domain.location_hotspot import LocationHotspot
from vibesensor.dsp.vibration_strength import vibration_strength_db_scalar


@dataclass(frozen=True)
class OrderFindingBuildContext:
    """Stable context for scoring and assembling a matched order finding."""

    effective_match_rate: float
    focused_speed_band: str | None
    per_location_dominant: bool
    match_rate: float
    min_match_rate: float
    constancy: float
    steadiness: float
    connected_locations: set[str]
    lang: str
    wheel_shared_fraction: float = 0.0


@dataclass(frozen=True)
class OrderFindingScore:
    """Typed scoring result consumed by final finding construction."""

    confidence: float
    ranking_score: float
    absolute_strength_db: float
    mean_floor: float
    mean_relative_error: float
    frequency_correlation: float
    phases_with_evidence: int
    per_phase_confidence: dict[str, float] | None
    diffuse_excitation: bool
    weak_spatial_separation: bool
    dominance_ratio: float | None
    location_line: object
    domain_hotspot: LocationHotspot | None
    strongest_location: str
    hotspot_speed_band: str


def _normalized_domain_hotspot(
    loc_result: LocationAnalysisResult | None,
) -> LocationHotspot | None:
    if loc_result is None:
        return None

    domain_hotspot = loc_result.hotspot
    supporting_locations = list(domain_hotspot.alternative_locations)
    if loc_result.second_location and loc_result.second_location not in supporting_locations:
        supporting_locations.append(loc_result.second_location)
    return replace(
        domain_hotspot,
        alternative_locations=tuple(supporting_locations),
        location_count=max(
            1,
            len({domain_hotspot.strongest_location, *supporting_locations} - {""}),
        ),
    )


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
    context: OrderFindingBuildContext,
) -> OrderFindingScore:
    """Compute confidence, localization, and ranking inputs for one matched hypothesis."""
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

    relevant_speed_bins = [context.focused_speed_band] if context.focused_speed_band else None
    windows, quiet_locations = _at_tracked_levels(match)
    location_line, loc_result = summarize_order_match_locations(
        windows,
        lang=context.lang,
        relevant_speed_bins=relevant_speed_bins,
        connected_locations=context.connected_locations,
        suspected_source=hypothesis.suspected_source,
        quiet_locations=quiet_locations,
    )
    domain_hotspot = _normalized_domain_hotspot(loc_result)
    weak_separation_edge = loc_result.weak_spatial_threshold if loc_result is not None else None
    weak_spatial_separation = (
        domain_hotspot.weak_spatial_separation if domain_hotspot is not None else True
    )
    dominance_ratio = domain_hotspot.dominance_ratio if domain_hotspot is not None else None
    localization_confidence = (
        domain_hotspot.localization_confidence or 0.05 if domain_hotspot is not None else 0.05
    )

    unique_match_locations = match.unique_match_locations
    no_wheel_override = loc_result.no_wheel_sensors if loc_result is not None else False
    localization_confidence, weak_spatial_separation, declared = apply_localization_override(
        suspected_source=hypothesis.suspected_source,
        per_location_dominant=context.per_location_dominant,
        unique_match_locations=unique_match_locations,
        connected_locations=context.connected_locations,
        matched=match.matched,
        no_wheel_override=no_wheel_override,
        localization_confidence=localization_confidence,
        weak_spatial_separation=weak_spatial_separation,
    )
    if declared:
        # Separation judged from the per-location evidence: no dominance edge to ease past.
        weak_separation_edge = None
    if domain_hotspot is not None:
        domain_hotspot = replace(
            domain_hotspot,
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
        no_wheel_sensors=no_wheel_override,
        path_compliance=match.compliance,
        zone_source=zone_source and not context.per_location_dominant,
        zone_match_rate=context.effective_match_rate * match.heard_share,
        wheel_shared_fraction=context.wheel_shared_fraction,
        run_match_rate=match.heard_match_rate,
    )

    ranking_score = (
        context.effective_match_rate
        * log1p(mean_amp / max(MEMS_NOISE_FLOOR_G, mean_floor))
        * max(0.0, (1.0 - min(1.0, mean_rel_err / (0.25 * match.compliance))))
    )

    return OrderFindingScore(
        confidence=confidence,
        ranking_score=ranking_score,
        absolute_strength_db=absolute_strength_db,
        mean_floor=mean_floor,
        mean_relative_error=mean_rel_err,
        frequency_correlation=corr or 0.0,
        phases_with_evidence=phases_with_evidence,
        per_phase_confidence=per_phase_confidence,
        diffuse_excitation=diffuse_excitation,
        weak_spatial_separation=weak_spatial_separation,
        dominance_ratio=dominance_ratio,
        location_line=location_line,
        domain_hotspot=domain_hotspot,
        strongest_location=loc_result.display_location if loc_result is not None else "",
        hotspot_speed_band=loc_result.speed_range if loc_result is not None else "",
    )
