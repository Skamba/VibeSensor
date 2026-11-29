"""The worksheet's order rows: each order the run found, at its level."""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from vibesensor.analysis.diagnosis.amplitudes import LocatedSamples
from vibesensor.analysis.diagnosis.order_evidence import (
    matched_speed_range,
    order_hz_per_kmh,
    order_presence_ratio,
    reference_speed_kmh,
)
from vibesensor.analysis.diagnosis.verdict import at_most_moderate
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import ConfidenceLevel
from vibesensor.summary.diagnosis_contracts import OrderCodeValue, OrderFindingRow

_MAX_ORDER_ROWS = 6


def _is_candidate(finding: Finding, candidate: Finding | None) -> bool:
    return candidate is not None and finding.finding_id == candidate.finding_id


def order_finding_rows(
    candidate: Finding | None,
    level: ConfidenceLevel | None,
    findings: Sequence[Finding],
    located: LocatedSamples,
    braking: Sequence[tuple[float, float]],
    engine_alike: frozenset[str] = frozenset(),
) -> list[OrderFindingRow]:
    """Surfaced order-tracked findings, one per order, the diagnosed one first at its level.

    Orders are listed from Moderate up; a repeated order keeps its best-ranked
    finding. The diagnosed source's other order is listed once even when weak on
    its own: a mechanic reads T1 with T2 present differently from T1 alone. An
    order the engine may have caused in some gear (*engine_alike*) is never
    listed as Strong.
    """
    surfaced = [
        finding for finding in findings if finding.order_code is not None and finding.should_surface
    ]
    tracked = [
        finding
        for finding in surfaced
        if _is_candidate(finding, candidate) or finding.confidence_level is not ConfidenceLevel.WEAK
    ]
    if candidate is not None:
        listed = {
            finding.order_code
            for finding in tracked
            if finding.suspected_source is candidate.suspected_source
        }
        for finding in surfaced:
            if (
                finding.suspected_source is candidate.suspected_source
                and finding.order_code not in listed
            ):
                listed.add(finding.order_code)
                tracked.append(finding)
    tracked.sort(key=lambda finding: not _is_candidate(finding, candidate))
    # One row per order: the same order found again at another corner or speed
    # band belongs in the per-location amplitudes, not in a second worksheet row.
    per_order: dict[str, Finding] = {}
    for finding in tracked:
        per_order.setdefault(cast(str, finding.order_code), finding)
    rows: list[OrderFindingRow] = []
    for finding in list(per_order.values())[:_MAX_ORDER_ROWS]:
        diagnosed = _is_candidate(finding, candidate)
        hz_per_kmh = order_hz_per_kmh(finding)
        reference_speed = reference_speed_kmh(finding)
        speed_min, speed_max = matched_speed_range(finding)
        location = finding.location.strongest_location if finding.location else None
        rows.append(
            {
                "finding_id": finding.finding_id,
                "source": str(finding.suspected_source),
                "order_code": cast(OrderCodeValue, finding.order_code),
                "location": location or finding.strongest_location,
                "frequency_hz": (
                    hz_per_kmh * reference_speed
                    if hz_per_kmh is not None and reference_speed is not None
                    else None
                ),
                "reference_speed_kmh": reference_speed,
                "speed_min_kmh": speed_min,
                "speed_max_kmh": speed_max,
                "phases": list(finding.phases_detected),
                "presence_ratio": order_presence_ratio(finding, located, braking),
                "confidence_level": (
                    level
                    if diagnosed and level is not None
                    else (
                        at_most_moderate(finding.confidence_level)
                        if finding.finding_id in engine_alike
                        else finding.confidence_level
                    )
                ).value,
            }
        )
    return rows
