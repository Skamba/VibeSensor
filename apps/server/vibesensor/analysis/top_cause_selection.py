"""Select a run's top causes: the best finding of each source, ranked."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace

from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource


def group_findings_by_source(
    findings: Sequence[Finding],
) -> list[tuple[float, Finding]]:
    """Group findings by source and return ranked representatives.

    Wheel/tire findings at distinct ``strongest_location`` values are kept
    in separate groups so that multi-corner faults surface independently.
    Other sources group by ``suspected_source`` only.

    Collects unique order labels from all members of a source group
    and attaches them as signatures on the representative Finding.

    Returns ``(score, representative_domain)``
    pairs sorted by score descending.
    """
    groups: dict[str, list[Finding]] = defaultdict(list)
    for f in findings:
        loc_norm = (f.strongest_location or "").strip().lower()
        if f.suspected_source is VibrationSource.WHEEL_TIRE and loc_norm:
            key = f"{f.suspected_source}::{loc_norm}"
        else:
            key = str(f.suspected_source)
        groups[key].append(f)

    grouped: list[tuple[float, Finding]] = []
    for members in groups.values():
        members_sorted = sorted(
            members,
            key=lambda f: f.phase_adjusted_score,
            reverse=True,
        )
        best = members_sorted[0]
        # Collect unique order labels from all group members as signatures
        labels = dict.fromkeys(member.order.strip() for member in members_sorted if member.order)
        best = replace(best, signatures=tuple(label for label in labels if label))
        grouped.append((best.phase_adjusted_score, best))

    grouped.sort(key=lambda item: item[0], reverse=True)
    return grouped


def select_top_causes(
    findings: Sequence[Finding],
    *,
    drop_off_points: float = 15.0,
    max_causes: int = 3,
) -> tuple[Finding, ...]:
    """Group findings by source, rank, and trim by drop-off.

    Returns domain Finding objects for the selected top causes.
    """
    surfaceable = [f for f in findings if f.should_surface]
    if not surfaceable:
        return ()

    grouped = group_findings_by_source(surfaceable)
    best_score_pct = grouped[0][0] * 100.0
    threshold_pct = best_score_pct - drop_off_points

    selected: list[Finding] = []
    for score, finding in grouped:
        if (score * 100.0) >= threshold_pct or not selected:
            selected.append(finding)
        if len(selected) >= max_causes:
            break

    return tuple(selected)
