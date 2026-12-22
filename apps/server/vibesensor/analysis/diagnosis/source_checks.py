"""What the run checked each source family for, and with what result."""

from __future__ import annotations

from collections.abc import Sequence

from vibesensor.analysis.diagnosis.references import RunReferences
from vibesensor.analysis.diagnosis.verdict import is_faint
from vibesensor.domain.capture_readiness import (
    CaptureCapabilities,
    DrivelineCapability,
    EngineCapability,
    WheelCapability,
)
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import ConfidenceLevel, VibrationSource
from vibesensor.summary.diagnosis_contracts import (
    SourceCheck,
    SourceCheckReason,
    SourceCheckStatus,
    SpeedDependenceValue,
)

_ORDER_SOURCES: tuple[VibrationSource, ...] = (
    VibrationSource.WHEEL_TIRE,
    VibrationSource.DRIVELINE,
    VibrationSource.ENGINE,
    VibrationSource.BRAKES,
)


def build_source_checks(
    candidate: Finding | None,
    findings: Sequence[Finding],
    refs: RunReferences,
    speed_dependence: SpeedDependenceValue | None,
    *,
    braked: bool,
    same_rhythm: VibrationSource | None,
    no_fault: bool,
) -> list[SourceCheck]:
    """What the run checked each source family for, and with what result.

    On a no-fault run, a source whose orders were found only faintly (the
    residual a healthy car has) is ruled out as ``faint_only``, not listed as a
    candidate the verdict contradicts.
    """
    diagnosed = candidate.suspected_source if candidate is not None else None
    surfaced = [
        finding
        for finding in findings
        if finding.order_code is not None
        and finding.should_surface
        and finding.confidence_level is not ConfidenceLevel.WEAK
    ]
    found = {finding.suspected_source for finding in surfaced}
    seen = {
        finding.suspected_source for finding in surfaced if not (no_fault and is_faint(finding))
    }

    def check(source: VibrationSource) -> tuple[SourceCheckStatus, SourceCheckReason | None]:
        if source is VibrationSource.ENGINE and refs.electric:
            return "not_applicable", "electric_car"
        if source is diagnosed:
            return "candidate", None
        # The neutral coast-down excludes a source whatever its order match says,
        # and without needing its order reference.
        if (coast_reason := _coast_ruled_out_reason(source, speed_dependence)) is not None:
            return "ruled_out", coast_reason
        if source in seen:
            return "candidate", None
        if source in found:
            return "ruled_out", "faint_only"
        if source is same_rhythm:
            # Without measured RPM it turns at the diagnosed order's rhythm (the
            # engine in some gear, or a road-speed order in top gear).
            return "not_testable", "same_rhythm_as_candidate"
        if source is VibrationSource.WHEEL_TIRE and diagnosed is VibrationSource.BRAKES:
            # The wheel order was there, but only while braking: not a wheel or tire.
            return "ruled_out", "only_while_braking"
        return _unmatched_check(source, refs, braked=braked)

    checks: list[SourceCheck] = []
    for source in _ORDER_SOURCES:
        status, reason = check(source)
        checks.append({"source": str(source), "status": status, "reason": reason})
    return checks


def _unmatched_check(
    source: VibrationSource, refs: RunReferences, *, braked: bool
) -> tuple[SourceCheckStatus, SourceCheckReason]:
    """What finding no order of *source* proves: what the run could test decides.

    The references decide that as before the run (``capture_capabilities``):
    measured RPM places the engine orders without the speed, tire or drive ratios.
    """
    capability = _family_capability(source, refs.capabilities)
    if capability == "measured":
        # Measured RPM also shows when the engine ran; with it off for most of
        # the drive (a hybrid driving electrically) its orders were not tested.
        if not refs.engine_ran:
            return "not_testable", "engine_not_running"
        return "ruled_out", "no_matching_order"
    if (untested := _UNTESTED_REASONS.get(capability)) is not None:
        # A missing reference, or a typed-in speed: every order was placed at
        # that speed, so no match proves nothing unless the car held it (and
        # it never drops, so braking cannot be seen).
        return "not_testable", untested
    if refs.speed_missing or (source is VibrationSource.ENGINE and refs.rpm_source == "none"):
        # With a top-gear ratio the RPM is estimated from the speed: no RPM
        # then means the drive had no live speed to estimate it from.
        return "not_testable", "speed_missing"
    if source is VibrationSource.BRAKES:
        if not braked:
            # Coasting is not braking: judder shows only with the brakes on.
            return "not_testable", "no_braking"
        if refs.electric or refs.hybrid:
            # Regenerative braking slows an EV or PHEV at up to about 0.3 g, often
            # without the discs: a firm stop need not have tested them.
            return "ruled_out_estimated", "regen_braking"
    if (estimate := _estimate_reason(capability, refs)) is not None:
        return "ruled_out_estimated", estimate
    return "ruled_out", "no_matching_order"


# What a family's capability leaves untested (``capture_capabilities``).
_UNTESTED_REASONS: dict[str, SourceCheckReason] = {
    "missing_tire": "no_tire_reference",
    "missing_final_drive": "no_drive_reference",
    "missing_ratios": "no_drive_reference",
    "missing_top_gear": "no_engine_reference",
    "manual_speed": "manual_speed",
}


def _family_capability(
    source: VibrationSource, capabilities: CaptureCapabilities
) -> WheelCapability | DrivelineCapability | EngineCapability:
    if source is VibrationSource.ENGINE:
        return capabilities.engine
    if source is VibrationSource.DRIVELINE:
        return capabilities.driveline
    return capabilities.wheel


def _estimate_reason(
    capability: WheelCapability | DrivelineCapability | EngineCapability, refs: RunReferences
) -> SourceCheckReason | None:
    """Why a no-match rests on an estimate, or ``None`` when it does not.

    *capability* is the family's (``capture_capabilities``): weak library ratios
    hedge the driveline and the engine, naming the final drive first; engine RPM
    estimated from speed always assumes top gear, and a plug-in hybrid's engine
    may have been off while it drove electrically.
    """
    if capability == "hybrid_estimated":
        return "engine_may_be_off"
    if capability == "estimated_final_drive":
        return "estimated_final_drive"
    if capability == "estimated_ratios":
        return "estimated_final_drive" if refs.estimated_final_drive else "estimated_top_gear"
    if capability == "estimated_top_gear":
        return "top_gear_assumed"
    return None


def _coast_ruled_out_reason(
    source: VibrationSource,
    speed_dependence: SpeedDependenceValue | None,
) -> SourceCheckReason | None:
    if speed_dependence == "vehicle_speed" and source is VibrationSource.ENGINE:
        return "stayed_in_neutral"
    if speed_dependence == "engine_speed" and source is not VibrationSource.ENGINE:
        return "stopped_in_neutral"
    return None
