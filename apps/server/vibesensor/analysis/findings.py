"""All findings of a run, ranked: missing references, rotation orders and other peaks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import numpy as np

from vibesensor.analysis._reference_findings import build_reference_findings
from vibesensor.analysis.orders.pipeline import OrderAnalysisSession
from vibesensor.analysis.peaks.findings import (
    build_persistent_peak_findings,
    collect_order_frequencies,
)
from vibesensor.analysis.phase_segmentation import diagnostic_sample_mask
from vibesensor.analysis.run_data_preparation import PreparedRunData
from vibesensor.domain.finding import Finding
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sample_columns import SampleColumns

__all__ = ["build_findings", "finalize_findings"]

_MIN_DIAGNOSTIC_SAMPLES = 5


def finalize_findings(findings: Sequence[Finding]) -> tuple[Finding, ...]:
    """*findings* in report order, all but the missing references numbered ``F###``.

    The missing references come first, then the diagnostic findings and then the
    informational ones, each most confident first.
    """
    ranked = sorted(
        [finding for finding in findings if not finding.is_reference],
        key=lambda finding: (finding.is_diagnostic, finding.rank_key),
        reverse=True,
    )
    return (
        *[finding for finding in findings if finding.is_reference],
        *[
            replace(finding, finding_id=f"F{number:03d}")
            for number, finding in enumerate(ranked, start=1)
        ],
    )


def build_findings(
    context: RunMetadata,
    samples: SampleColumns,
    prepared: PreparedRunData,
) -> tuple[Finding, ...]:
    """Build and rank all findings for a completed run.

    Coordinates reference checks (speed, wheel, engine, sample-rate), order
    analysis, and persistent-peak detection.  Results are partitioned into
    reference / diagnostic / informational buckets and sorted so the most
    confident diagnostic finding appears first.
    """
    reference_findings, engine_ref_sufficient = build_reference_findings(
        context=context,
        table=prepared.drive_table,
        speed_sufficient=prepared.speed_sufficient,
    )
    # Orders and peaks are looked for while driving; the whole run where hardly
    # any of it was.
    table = prepared.drive_table
    phases = prepared.per_sample_phases
    noise_baseline_g = prepared.run_noise_baseline_g
    diagnostic = diagnostic_sample_mask(phases)
    if sum(diagnostic) >= _MIN_DIAGNOSTIC_SAMPLES:
        rows = np.flatnonzero(diagnostic)
        samples = samples.subset(rows)
        table = table.subset(rows)
        phases = [phases[row] for row in rows.tolist()]
        noise_baseline_g = None

    order_findings = OrderAnalysisSession(
        context=context,
        samples=samples,
        table=table,
        per_sample_phases=phases,
        prepared=prepared,
        engine_ref_sufficient=engine_ref_sufficient,
    ).analyze()
    peak_findings = build_persistent_peak_findings(
        table=table,
        order_finding_freqs=collect_order_frequencies(order_findings),
        per_sample_phases=phases,
        run_noise_baseline_g=noise_baseline_g,
    )
    return finalize_findings([*reference_findings, *order_findings, *peak_findings])
