"""The findings that say which reference of the order analysis a run is missing."""

from __future__ import annotations

import numpy as np

from vibesensor.analysis._reference_resolution import effective_engine_rpm
from vibesensor.analysis.constants import SPEED_COVERAGE_MIN_PCT
from vibesensor.analysis.drive_table import DriveTable
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import FindingKind, VibrationSource
from vibesensor.recording.run_schema import RunMetadata

__all__ = ["SPEED_REFERENCE_FINDING_ID", "build_reference_findings"]

# The run had too little road speed (live speed missing, or the car stood still)
# to place any road-speed order: the order analysis compared none.
SPEED_REFERENCE_FINDING_ID = "REF_SPEED"


def build_reference_findings(
    *, context: RunMetadata, table: DriveTable, speed_sufficient: bool
) -> tuple[list[Finding], bool]:
    """A finding for each missing reference, and whether the engine orders can be tested."""
    # An EV has no engine: its motor turns at the driveshaft order (the final
    # drive is the motor-to-wheel reduction), so engine orders are not tested.
    engine_sufficient = not context.electric and _engine_rpm_covers(table, context)
    missing = {
        SPEED_REFERENCE_FINDING_ID: not speed_sufficient,
        "REF_WHEEL": speed_sufficient and context.tire_circumference_m is None,
        "REF_ENGINE": not engine_sufficient and not context.electric,
        "REF_SAMPLE_RATE": not context.raw_sample_rate_hz or context.raw_sample_rate_hz <= 0,
    }
    sources = {
        "REF_WHEEL": VibrationSource.WHEEL_TIRE,
        "REF_ENGINE": VibrationSource.ENGINE,
    }
    findings = [
        Finding(
            finding_id=finding_id,
            suspected_source=sources.get(finding_id, VibrationSource.UNKNOWN),
            kind=FindingKind.REFERENCE,
        )
        for finding_id, is_missing in missing.items()
        if is_missing
    ]
    return findings, engine_sufficient


def _engine_rpm_covers(table: DriveTable, context: RunMetadata) -> bool:
    """Enough of the samples have an engine RPM (``effective_engine_rpm``)."""
    if not table.size:
        return False
    known = int(np.count_nonzero(~np.isnan(effective_engine_rpm(table, context).rpm)))
    return known / table.size * 100.0 >= SPEED_COVERAGE_MIN_PCT
