"""The stored and public payload of a domain ``Finding``."""

from __future__ import annotations

from typing import cast

from vibesensor.common.json_utils import i18n_ref, payload_value_from_json
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_evidence import FindingEvidence
from vibesensor.summary.contracts import (
    FindingEvidenceMetrics,
    FindingPayload,
    LocationHotspotPayload,
    MatchedPoint,
    PhaseEvidence,
    SensorLevel,
)

__all__ = ["finding_payload_from_domain"]


def _phase_evidence_payload(finding: Finding) -> PhaseEvidence | None:
    if finding.cruise_fraction <= 0.0 and not finding.phases_detected:
        return None
    phase_evidence: PhaseEvidence = {"cruise_fraction": finding.cruise_fraction}
    if finding.phases_detected:
        phase_evidence["phases_detected"] = list(finding.phases_detected)
    return phase_evidence


def _location_hotspot_payload(finding: Finding) -> LocationHotspotPayload | None:
    if finding.location is None:
        return None
    loc = finding.location
    hotspot: LocationHotspotPayload = {
        "top_location": loc.strongest_location,
        "dominance_ratio": loc.dominance_ratio,
        "localization_confidence": loc.localization_confidence,
        "weak_spatial_separation": loc.weak_spatial_separation,
        "ambiguous_location": loc.ambiguous,
    }
    if loc.alternative_locations:
        hotspot["ambiguous_locations"] = list(loc.alternative_locations)
    if loc.location_count is not None:
        hotspot["location_count"] = loc.location_count
    return hotspot


def finding_payload_from_domain(finding: Finding) -> FindingPayload:
    """Project a domain ``Finding`` into the persisted/public finding payload.

    Key insertion order is part of the persisted JSON shape and must stay stable.
    """

    payload: dict[str, object] = {
        "finding_id": finding.finding_id,
        "finding_key": finding.finding_key,
        "confidence": finding.confidence,
    }
    if finding.frequency_hz is not None:
        payload["frequency_hz"] = finding.frequency_hz
    if finding.severity:
        payload["severity"] = finding.severity
    if finding.order:
        payload["order"] = finding.order
    payload["strongest_location"] = finding.strongest_location
    payload["strongest_speed_band"] = finding.strongest_speed_band
    if finding.dominant_phase:
        payload["dominant_phase"] = finding.dominant_phase
    payload["dominance_ratio"] = finding.dominance_ratio
    payload["weak_spatial_separation"] = finding.weak_spatial_separation
    payload["diffuse_excitation"] = finding.diffuse_excitation
    payload["ranking_score"] = finding.ranking_score
    payload["peak_classification"] = finding.peak_classification
    payload["suspected_source"] = str(finding.suspected_source)
    payload["finding_kind"] = str(finding.kind)
    payload["signatures_observed"] = list(finding.signatures)

    if finding.matched_points:
        payload["matched_points"] = [
            MatchedPoint(
                t_s=point.t_s,
                speed_kmh=point.speed_kmh,
                predicted_hz=point.predicted_hz,
                matched_hz=point.matched_hz,
                rel_error=point.rel_error,
                amp=point.amp,
                location=point.location,
                heard=point.heard,
                phase=point.phase,
            )
            for point in finding.matched_points
        ]
    if finding.sensor_levels:
        payload["sensor_levels"] = [
            SensorLevel(
                location=level.location,
                level_g=level.level_g,
                floor_g=level.floor_g,
                windows=level.windows,
            )
            for level in finding.sensor_levels
        ]
    if finding.evidence is not None:
        payload["evidence_metrics"] = _evidence_metrics(finding.evidence)
    phase_evidence = _phase_evidence_payload(finding)
    if phase_evidence is not None:
        payload["phase_evidence"] = phase_evidence
    hotspot = _location_hotspot_payload(finding)
    if hotspot is not None:
        payload["location_hotspot"] = hotspot

    payload["evidence_summary"] = ""
    payload["frequency_hz_or_order"] = (
        finding.frequency_hz if finding.frequency_hz is not None else finding.order
    )
    payload["amplitude_metric"] = {
        "name": "vibration_strength_db",
        "value": finding.vibration_strength_db,
        "units": "dB",
        "definition": payload_value_from_json(i18n_ref("METRIC_VIBRATION_STRENGTH_DB")),
    }
    payload["confidence_level"] = finding.confidence_level.value
    return cast(FindingPayload, payload)


def _evidence_metrics(ev: FindingEvidence) -> FindingEvidenceMetrics:
    metrics: FindingEvidenceMetrics = {
        "match_rate": ev.match_rate,
        "presence_ratio": ev.presence_ratio,
        "burstiness": ev.burstiness,
        "spatial_concentration": ev.spatial_concentration,
        "frequency_correlation": ev.frequency_correlation,
        "speed_uniformity": ev.speed_uniformity,
        "spatial_uniformity": ev.spatial_uniformity,
    }
    if ev.global_match_rate is not None:
        metrics["global_match_rate"] = ev.global_match_rate
    if ev.focused_speed_band is not None:
        metrics["focused_speed_band"] = ev.focused_speed_band
    if ev.mean_relative_error is not None:
        metrics["mean_relative_error"] = ev.mean_relative_error
    if ev.mean_noise_floor_db is not None:
        metrics["mean_noise_floor_db"] = ev.mean_noise_floor_db
    if ev.possible_samples is not None:
        metrics["possible_samples"] = ev.possible_samples
    if ev.matched_samples is not None:
        metrics["matched_samples"] = ev.matched_samples
    if ev.snr_db is not None:
        metrics["snr_db"] = ev.snr_db
    if ev.vibration_strength_db is not None:
        metrics["vibration_strength_db"] = ev.vibration_strength_db
    if ev.phases_with_evidence is not None:
        metrics["phases_with_evidence"] = ev.phases_with_evidence
    if ev.phase_confidences:
        metrics["per_phase_confidence"] = dict(ev.phase_confidences)
    return metrics
