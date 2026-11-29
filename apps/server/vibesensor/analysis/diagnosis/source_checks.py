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
    same_rhythm: VibrationSource | None = None,
    no_fault: bool = False,
) -> list[SourceCheck]:
    """What the run checked each source family for, and with what result.

    On a no-fault run, a source whose orders were found only faintly (the
    residual a healthy car has) is ruled out as ``faint_only``, not listed as a
    candidate the verdict contradicts.
    """
    rpm_source = refs.rpm_source
    capabilities = refs.capabilities
    surfaced = [
        finding
        for finding in findings
        if finding.order_code is not None
        and finding.should_surface
        and finding.confidence_level is not ConfidenceLevel.WEAK
    ]
    seen = {
        finding.suspected_source for finding in surfaced if not (no_fault and is_faint(finding))
    }
    faint_only = {finding.suspected_source for finding in surfaced} - seen
    if candidate is not None:
        seen.add(candidate.suspected_source)
    checks: list[SourceCheck] = []
    for source in _ORDER_SOURCES:
        if source is VibrationSource.ENGINE and refs.electric:
            checks.append(
                {"source": str(source), "status": "not_applicable", "reason": "electric_car"}
            )
            continue
        # The neutral coast-down excludes a source whatever its order match says,
        # and without needing its order reference.
        coast_reason = _coast_ruled_out_reason(source, speed_dependence)
        if coast_reason is not None and (
            candidate is None or source is not candidate.suspected_source
        ):
            checks.append({"source": str(source), "status": "ruled_out", "reason": coast_reason})
            continue
        if source in seen:
            checks.append({"source": str(source), "status": "candidate", "reason": None})
            continue
        if source in faint_only:
            checks.append({"source": str(source), "status": "ruled_out", "reason": "faint_only"})
            continue
        if source is same_rhythm:
            # Without measured RPM it turns at the diagnosed order's rhythm (the
            # engine in some gear, or a road-speed order in top gear).
            checks.append(
                {
                    "source": str(source),
                    "status": "not_testable",
                    "reason": "same_rhythm_as_candidate",
                }
            )
            continue
        if source is VibrationSource.BRAKES:
            checks.append(_brakes_check(refs, capabilities.wheel, braked=braked))
            continue
        if (
            source is VibrationSource.WHEEL_TIRE
            and candidate is not None
            and candidate.suspected_source is VibrationSource.BRAKES
        ):
            # The wheel order was there, but only while braking: not a wheel or tire.
            checks.append(
                {"source": str(source), "status": "ruled_out", "reason": "only_while_braking"}
            )
            continue
        # The references decide what the family can be tested for, as before the
        # run (``capture_capabilities``): measured RPM places the engine orders
        # without the speed, tire or drive ratios.
        capability = _family_capability(source, capabilities)
        measured_engine = capability == "measured"
        reason: SourceCheckReason | None
        if measured_engine:
            # Measured RPM also shows when the engine ran; with it off for most of
            # the drive (a hybrid driving electrically) its orders were not tested.
            reason = None if refs.engine_ran else "engine_not_running"
        elif (untested := _UNTESTED_REASONS.get(capability)) is not None:
            # A missing reference, or a typed-in speed: every order was placed at
            # that speed, so no match proves nothing unless the car held it.
            reason = untested
        elif refs.speed_missing or (source is VibrationSource.ENGINE and rpm_source == "none"):
            # With a top-gear ratio the RPM is estimated from the speed: no RPM
            # then means the drive had no live speed to estimate it from.
            reason = "speed_missing"
        else:
            reason = None
        if reason is not None:
            checks.append({"source": str(source), "status": "not_testable", "reason": reason})
            continue
        estimate = None if measured_engine else _estimate_reason(capability, refs)
        checks.append(
            {
                "source": str(source),
                "status": "ruled_out" if estimate is None else "ruled_out_estimated",
                "reason": estimate or "no_matching_order",
            }
        )
    return checks


def _brakes_check(refs: RunReferences, wheel: WheelCapability, *, braked: bool) -> SourceCheck:
    """Brake judder is a wheel order while braking: it needs the tire size and real braking.

    *wheel* is what the references let the run test for wheel orders. An EV's or
    PHEV's stops may have been on regeneration alone, so its brakes are ruled
    out only with a hedge.
    """
    reason: SourceCheckReason | None
    if (untested := _UNTESTED_REASONS.get(wheel)) is not None:
        # A typed-in speed never drops, so braking cannot be seen.
        reason = untested
    elif refs.speed_missing:
        reason = "speed_missing"
    elif not braked:
        # Coasting is not braking: judder shows only with the brakes on.
        reason = "no_braking"
    elif refs.electric or refs.hybrid:
        # Regenerative braking slows an EV or PHEV at up to about 0.3 g, often
        # without the discs: a firm stop need not have tested them.
        return {
            "source": str(VibrationSource.BRAKES),
            "status": "ruled_out_estimated",
            "reason": "regen_braking",
        }
    else:
        return {
            "source": str(VibrationSource.BRAKES),
            "status": "ruled_out",
            "reason": "no_matching_order",
        }
    return {"source": str(VibrationSource.BRAKES), "status": "not_testable", "reason": reason}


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
