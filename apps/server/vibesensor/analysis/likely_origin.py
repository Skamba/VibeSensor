"""The run's most likely origin: where the top-ranked finding is strongest, and how clearly."""

from __future__ import annotations

from collections.abc import Sequence

from vibesensor.common.json_types import JsonValue
from vibesensor.common.json_utils import i18n_ref, payload_value_from_json
from vibesensor.domain.finding import Finding
from vibesensor.domain.location_hotspot import LocationHotspot
from vibesensor.summary.contracts import PayloadValue, SuspectedVibrationOriginPayload

# A second finding elsewhere at this share of the top one's confidence is as good a candidate.
_NEAR_TIE_CONFIDENCE_RATIO = 0.7
_PHASE_ONSETS = frozenset({"acceleration", "deceleration", "coast_down"})


def most_likely_origin(findings: Sequence[Finding]) -> SuspectedVibrationOriginPayload:
    """The ``most_likely_origin`` of a run whose ranked, non-reference findings are *findings*."""
    if not findings:
        return {
            "location": "unknown",
            "alternative_locations": [],
            "suspected_source": "unknown",
            "dominance_ratio": None,
            "weak_spatial_separation": True,
            "explanation": payload_value_from_json(i18n_ref("ORIGIN_NO_RANKED_FINDING_AVAILABLE")),
        }
    top = findings[0]
    hotspot = top.location or LocationHotspot(weak_spatial_separation=top.weak_spatial_separation)
    primary = (hotspot.strongest_location or top.strongest_location or "unknown").strip()
    dominance = (
        hotspot.dominance_ratio if hotspot.dominance_ratio is not None else top.dominance_ratio
    )
    alternatives = [location.strip() for location in hotspot.alternative_locations]
    weak = (
        hotspot.weak_spatial_separation
        or hotspot.ambiguous
        or (
            dominance is not None
            and dominance < LocationHotspot.weak_spatial_threshold(hotspot.location_count)
        )
    )
    contender = _location_of(findings[1]) if len(findings) > 1 else ""
    if (
        contender
        and contender != primary
        and top.effective_confidence > 0.0
        and findings[1].effective_confidence / top.effective_confidence
        >= _NEAR_TIE_CONFIDENCE_RATIO
    ):
        weak = True
        alternatives.append(contender)
    supporting = [
        location for location in dict.fromkeys(alternatives) if location and location != primary
    ]
    location = " / ".join([primary, *supporting]) if weak else primary
    source = str(top.suspected_source)
    return {
        "location": location,
        "alternative_locations": supporting,
        "suspected_source": source,
        "dominance_ratio": dominance,
        "weak_spatial_separation": weak,
        "speed_band": top.strongest_speed_band,
        "dominant_phase": top.dominant_phase,
        "explanation": _explanation(top, source, location, dominance, weak=weak),
    }


def _location_of(finding: Finding) -> str:
    located = finding.location.strongest_location if finding.location else ""
    return (located or finding.strongest_location or "").strip()


def _explanation(
    top: Finding, source: str, location: str, dominance: float | None, *, weak: bool
) -> PayloadValue:
    parts: list[JsonValue] = [
        i18n_ref(
            "ORIGIN_EXPLANATION_FINDING_1",
            source=source,
            speed_band=top.strongest_speed_band or "unknown",
            location=location,
            dominance=f"{dominance:.2f}x" if dominance is not None else "n/a",
        )
    ]
    if weak:
        parts.append(i18n_ref("WEAK_SPATIAL_SEPARATION_INSPECT_NEARBY"))
    if top.dominant_phase in _PHASE_ONSETS:
        parts.append(i18n_ref("ORIGIN_PHASE_ONSET_NOTE", phase=top.dominant_phase))
    return payload_value_from_json(parts[0] if len(parts) == 1 else parts)
