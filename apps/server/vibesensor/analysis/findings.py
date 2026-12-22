"""All findings of a run, ranked: missing references, rotation orders and other peaks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import numpy as np

from vibesensor.analysis._reference_findings import build_reference_findings
from vibesensor.analysis._reference_resolution import tire_reference_from_context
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


def finalize_findings(
    findings: Sequence[Finding],
) -> tuple[Finding, ...]:
    """Partition, rank by confidence, and assign stable ``F###`` IDs.

    Returns domain ``Finding`` objects in canonical order: references first,
    then diagnostics sorted by confidence/score, then informational.
    """
    refs = [finding for finding in findings if finding.is_reference]
    diags = sorted(
        [finding for finding in findings if finding.is_diagnostic],
        key=lambda finding: finding.rank_key,
        reverse=True,
    )
    infos = sorted(
        [finding for finding in findings if finding.is_informational],
        key=lambda finding: finding.rank_key,
        reverse=True,
    )
    counter = 0
    result: list[Finding] = []
    for finding in refs + diags + infos:
        if not finding.is_reference:
            counter += 1
            finding = replace(finding, finding_id=f"F{counter:03d}")
        result.append(finding)
    return tuple(result)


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
    tire_circumference_m, _ = tire_reference_from_context(context)
    reference_findings, engine_ref_sufficient = build_reference_findings(
        context=context,
        table=prepared.drive_table,
        speed_sufficient=prepared.speed_sufficient,
        tire_circumference_m=tire_circumference_m,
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
        tire_circumference_m=tire_circumference_m,
        engine_ref_sufficient=engine_ref_sufficient,
    ).analyze()
    peak_findings = build_persistent_peak_findings(
        table=table,
        order_finding_freqs=collect_order_frequencies(order_findings),
        per_sample_phases=phases,
        run_noise_baseline_g=noise_baseline_g,
    )
    return finalize_findings([*reference_findings, *order_findings, *peak_findings])
