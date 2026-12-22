"""Reference-finding helpers for diagnostics orchestration."""

from __future__ import annotations

import numpy as np

from vibesensor.analysis._reference_resolution import effective_engine_rpm
from vibesensor.analysis.constants import SPEED_COVERAGE_MIN_PCT
from vibesensor.analysis.drive_table import DriveTable
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import FindingKind, VibrationSource
from vibesensor.recording.run_schema import RunMetadata

__all__ = [
    "SPEED_REFERENCE_FINDING_ID",
    "build_reference_findings",
    "engine_reference_coverage_pct",
    "has_engine_reference",
]

# The run had too little road speed (live speed missing, or the car stood still)
# to place any road-speed order: the order analysis compared none.
SPEED_REFERENCE_FINDING_ID = "REF_SPEED"


def build_reference_findings(
    *,
    context: RunMetadata,
    table: DriveTable,
    speed_sufficient: bool,
    tire_circumference_m: float | None,
) -> tuple[list[Finding], bool]:
    """Build reference-missing findings and return engine reference sufficiency."""
    findings: list[Finding] = []
    if not speed_sufficient:
        findings.append(
            Finding(
                finding_id=SPEED_REFERENCE_FINDING_ID,
                suspected_source=VibrationSource.UNKNOWN,
                kind=FindingKind.REFERENCE,
            )
        )

    if speed_sufficient and not (tire_circumference_m and tire_circumference_m > 0):
        findings.append(
            Finding(
                finding_id="REF_WHEEL",
                suspected_source=VibrationSource.WHEEL_TIRE,
                kind=FindingKind.REFERENCE,
            )
        )

    # An EV has no engine: its motor turns at the driveshaft order (the final
    # drive is the motor-to-wheel reduction), so engine orders are not tested.
    engine_ref_sufficient = not context.electric and has_engine_reference(
        table,
        context=context,
        tire_circumference_m=tire_circumference_m,
    )
    if not engine_ref_sufficient and not context.electric:
        findings.append(
            Finding(
                finding_id="REF_ENGINE",
                suspected_source=VibrationSource.ENGINE,
                kind=FindingKind.REFERENCE,
            )
        )

    if not context.raw_sample_rate_hz or context.raw_sample_rate_hz <= 0:
        findings.append(
            Finding(
                finding_id="REF_SAMPLE_RATE",
                suspected_source=VibrationSource.UNKNOWN,
                kind=FindingKind.REFERENCE,
            )
        )
    return findings, engine_ref_sufficient


def engine_reference_coverage_pct(
    table: DriveTable,
    *,
    context: RunMetadata,
    tire_circumference_m: float | None,
) -> float:
    """The share of the samples with an engine RPM over 0 (``effective_engine_rpm``), in %."""
    if not table.size:
        return 0.0
    engine = effective_engine_rpm(table, context, tire_circumference_m)
    engine_ref_count = int(np.count_nonzero(engine.known & (engine.rpm > 0)))
    return engine_ref_count / table.size * 100.0


def has_engine_reference(
    table: DriveTable,
    *,
    context: RunMetadata,
    tire_circumference_m: float | None,
) -> bool:
    """Return whether the engine reference coverage is sufficient."""
    return bool(
        engine_reference_coverage_pct(
            table,
            context=context,
            tire_circumference_m=tire_circumference_m,
        )
        >= SPEED_COVERAGE_MIN_PCT
    )
