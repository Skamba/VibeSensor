"""What the driver feels: the causes ranked by the level at the felt reference."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, cast

from vibesensor.analysis.diagnosis.alternatives import road_alike
from vibesensor.analysis.diagnosis.amplitudes import to_mg
from vibesensor.analysis.diagnosis.references import RunReferences
from vibesensor.analysis.felt_ranking import (
    WORKSHOP_LEVELS,
    FeltAttribution,
    FeltCause,
    felt_ranking,
)
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.summary.diagnosis_contracts import (
    FeltCauseRow,
    FeltPayload,
    OrderCodeValue,
    SourceCheck,
)

if TYPE_CHECKING:
    from vibesensor.domain.test_run import TestRun


def felt_attribution(
    candidate: Finding | None,
    findings: Sequence[Finding],
    refs: RunReferences,
    source_checks: Sequence[SourceCheck],
) -> FeltAttribution:
    """The diagnosis's attribution of the orders, for the felt block.

    The sources it rules out are no felt cause, and an engine order that turns
    with a wheel or propshaft order in top gear (no measured RPM) is that
    order's line: the diagnosed source's where it is one of the two.
    """
    return FeltAttribution(
        ruled_out=frozenset(
            VibrationSource(check["source"])
            for check in source_checks
            if check["status"] in ("ruled_out", "ruled_out_estimated")
        ),
        line_of={
            finding.order_code: road
            for finding in findings
            if finding.order_code is not None and (road := road_alike(finding, refs)) is not None
        },
        owner=candidate.suspected_source if candidate is not None else None,
    )


def felt_payload(
    test_run: TestRun,
    findings: Sequence[Finding],
    bin_hz: float,
    attribution: FeltAttribution,
    *,
    no_fault: bool,
) -> FeltPayload:
    """The causes by their level at the felt reference sensor, against workshop limits.

    *findings* are the diagnosis's (an order the neutral coast-down put on
    another source is that source's), and so are the top causes standing for
    each source. A no-fault run names no cause, so it lists none.
    """
    attributed = {finding.finding_id: finding for finding in findings}
    top_causes = [attributed.get(cause.finding_id, cause) for cause in test_run.top_causes]
    ranking = felt_ranking(top_causes, findings, attribution)
    causes = () if no_fault else ranking.causes
    return {
        "reference": ranking.reference,
        "fallback": ranking.fallback,
        "causes": [_felt_row(cause, bin_hz) for cause in causes],
    }


def _felt_row(cause: FeltCause, bin_hz: float) -> FeltCauseRow:
    finding = cause.finding
    speeds = cause.speed_range_kmh
    limit = WORKSHOP_LEVELS.get(finding.suspected_source)
    return {
        "finding_id": finding.finding_id,
        "source": str(finding.suspected_source),
        "order_codes": [cast(OrderCodeValue, code) for code, _level in cause.order_levels_g],
        "level_mg": to_mg(cause.peak_g(bin_hz)),
        "share": cause.share,
        "speed_min_kmh": speeds[0] if speeds is not None else None,
        "speed_max_kmh": speeds[1] if speeds is not None else None,
        "severity": cause.severity(bin_hz),
        "workshop_mg": to_mg(limit.act_g) if limit is not None else None,
        "normal_mg": (
            to_mg(limit.normal_g) if limit is not None and limit.normal_g is not None else None
        ),
    }
