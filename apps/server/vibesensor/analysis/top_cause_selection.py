"""Select a run's top causes: the best finding of each source, ranked."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace

from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource

# A cause this many points of score (out of 100) under the best one is dropped.
_DROP_OFF_POINTS = 15.0
_MAX_CAUSES = 3


def group_findings_by_source(findings: Sequence[Finding]) -> list[Finding]:
    """The best finding of each source, highest score first.

    Wheel findings at different corners count as different sources, so faults
    at several corners surface separately. Each representative carries the order
    labels of its whole group as its signatures.
    """
    groups: dict[tuple[VibrationSource, str], list[Finding]] = defaultdict(list)
    for finding in findings:
        source = finding.suspected_source
        corner = (
            (finding.strongest_location or "").strip().lower()
            if source is VibrationSource.WHEEL_TIRE
            else ""
        )
        groups[source, corner].append(finding)

    representatives: list[Finding] = []
    for members in groups.values():
        members.sort(key=_score, reverse=True)
        labels = dict.fromkeys(member.order.strip() for member in members if member.order)
        signatures = tuple(label for label in labels if label)
        representatives.append(replace(members[0], signatures=signatures))
    return sorted(representatives, key=_score, reverse=True)


def _score(finding: Finding) -> float:
    return finding.phase_adjusted_score


def select_top_causes(findings: Sequence[Finding]) -> tuple[Finding, ...]:
    """The best finding of each source, as far as they score near the best one."""
    causes = group_findings_by_source([f for f in findings if f.should_surface])
    if not causes:
        return ()
    threshold_pct = _score(causes[0]) * 100.0 - _DROP_OFF_POINTS
    return tuple(cause for cause in causes if _score(cause) * 100.0 >= threshold_pct)[:_MAX_CAUSES]
