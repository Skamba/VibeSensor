"""What one analysed run found, and the cause and order its diagnosis names."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from vibesensor.domain.driving_segment import DrivingSegment
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource

__all__ = ["TestRun"]


@dataclass(frozen=True, slots=True)
class TestRun:
    """The run's findings and driving segments; ``top_causes`` are some of the findings, ranked."""

    driving_segments: tuple[DrivingSegment, ...] = ()
    findings: tuple[Finding, ...] = ()
    top_causes: tuple[Finding, ...] = ()

    _NON_FAULT_SOURCES = frozenset(
        {VibrationSource.BASELINE_NOISE, VibrationSource.TRANSIENT_IMPACT}
    )

    @property
    def diagnosis_candidate(self) -> Finding | None:
        """The finding the verdict names: the best surfaced, actionable fault candidate."""
        for finding in self.top_causes:
            if (
                finding.should_surface
                and finding.is_actionable
                and finding.suspected_source not in self._NON_FAULT_SOURCES
            ):
                return finding
        return None

    # A source's higher order names the diagnosis only when its peak is clearly louder
    # than the lower order's in the same windows: by at least 3 dB (1.4x the amplitude).
    HIGHER_ORDER_DOMINANCE_DB: ClassVar[float] = 3.0

    @property
    def diagnosis_order_finding(self) -> Finding | None:
        """The diagnosed source's physically dominant order (T1/T2, P1/P2, E1/E1.5/E2...).

        ``diagnosis_candidate`` names the source and its confidence: the order of
        that source that ranked best. A harmonic often ranks above its louder
        fundamental (it tracks a little more consistently), and two orders whose
        confidence both saturate rank on a coin toss, but workshop advice follows
        the dominant order. So this compares the candidate with the source's best
        other order by amplitude in the windows both matched, at the candidate's
        location when they share enough windows there, else at every location.
        The lower order (T1, P1, E1) wins unless the higher one (T2, P2, or an
        engine's firing order such as an inline-3's E1.5 or an inline-6's E3) is
        ``HIGHER_ORDER_DOMINANCE_DB`` louder. Without shared windows, or without
        another order, the candidate stays.
        """
        candidate = self.diagnosis_candidate
        if candidate is None or candidate.order_code is None:
            return candidate
        location = (
            candidate.location.strongest_location
            if candidate.location is not None
            else candidate.strongest_location
        )
        others = [
            finding
            for finding in self.findings
            if finding.suspected_source is candidate.suspected_source
            and finding.order_code is not None
            and finding.order_code != candidate.order_code
            and finding.should_surface
        ]
        if not others:
            return candidate
        other = max(
            others,
            key=lambda f: (
                f.strongest_location == candidate.strongest_location,
                f.phase_adjusted_score,
            ),
        )
        lower, higher = sorted((candidate, other), key=_order_multiple)
        excess_db = higher.level_over_db(lower, location=location)
        if excess_db is None:
            excess_db = higher.level_over_db(lower)
        if excess_db is None:
            return candidate
        return higher if excess_db >= self.HIGHER_ORDER_DOMINANCE_DB else lower


def _order_multiple(finding: Finding) -> float:
    """The multiple an order code names: 1 for T1, P1 and E1, 2 for T2, 1.5 for E1.5."""
    assert finding.order_code is not None
    return float(finding.order_code[1:])
