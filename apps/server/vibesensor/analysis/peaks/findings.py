"""Findings of persistent frequency peaks that no rotation order explains."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Collection, Iterable, Sequence
from dataclasses import replace

from vibesensor.analysis._sample_metrics import run_noise_baseline_g_from_table
from vibesensor.analysis.constants import ORDER_SUPPRESS_PERSISTENT_MIN_CONF
from vibesensor.analysis.drive_table import DriveTable
from vibesensor.analysis.peaks.accumulation import FREQ_BIN_HZ, peak_bins
from vibesensor.analysis.peaks.scoring import DriveTotals, peak_finding
from vibesensor.analysis.speed_profile_helpers import strongest_speed_band
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.domain.finding import Finding

# Of the persistent peaks, and as many of the transient ones.
PERSISTENT_PEAK_MAX_FINDINGS = 3

__all__ = ["build_persistent_peak_findings", "collect_order_frequencies"]


def collect_order_frequencies(order_findings: Iterable[Finding]) -> set[float]:
    """The frequencies confident order findings explain: no peak finding repeats them."""
    return {
        point.matched_hz
        for finding in order_findings
        if finding.effective_confidence >= ORDER_SUPPRESS_PERSISTENT_MIN_CONF
        for point in finding.matched_points
        if point.matched_hz > 0
    }


def build_persistent_peak_findings(
    *,
    table: DriveTable,
    order_finding_freqs: Collection[float],
    per_sample_phases: Sequence[DrivingPhase],
    run_noise_baseline_g: float | None = None,
) -> list[Finding]:
    """The best persistent peaks of the drive away from its orders, then the best transient ones."""
    if run_noise_baseline_g is None:
        run_noise_baseline_g = run_noise_baseline_g_from_table(table)
    drive = DriveTotals.of(table, run_noise_baseline_g)
    # The order frequencies nearest a bin are the ones either side of it.
    order_hz = sorted(order_finding_freqs)

    def is_order(center_hz: float) -> bool:
        at = bisect_left(order_hz, center_hz)
        return any(abs(center_hz - hz) < FREQ_BIN_HZ for hz in order_hz[max(0, at - 1) : at + 1])

    found = sorted(
        (
            (peak_finding(peaks, drive), peaks)
            for peaks in peak_bins(table, per_sample_phases)
            if not is_order(peaks.center_hz)
        ),
        key=lambda item: item[0].ranking_score,
        reverse=True,
    )
    persistent = [item for item in found if not item[0].is_informational]
    transient = [item for item in found if item[0].is_informational]
    # The speed band is a pass over a bin's peaks, so only the ones kept get it.
    return [
        replace(finding, strongest_speed_band=strongest_speed_band(peaks.speed_amp_pairs))
        for finding, peaks in (
            *persistent[:PERSISTENT_PEAK_MAX_FINDINGS],
            *transient[:PERSISTENT_PEAK_MAX_FINDINGS],
        )
    ]
