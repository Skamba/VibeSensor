"""Engine orders that share a road-speed order's rhythm in top gear: aliases and alternatives."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from math import log
from typing import cast

from vibesensor.analysis.diagnosis.amplitudes import strongest_row_location
from vibesensor.analysis.diagnosis.references import RunReferences
from vibesensor.domain.engine_profile import EngineOrder
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.domain.locations import location_code_for_label
from vibesensor.dsp.order_bands import ORDER_TOLERANCE_REL
from vibesensor.summary.diagnosis_contracts import (
    DiagnosisAlternative,
    LocationAmplitudeRow,
    OrderCodeValue,
)

# The road-speed orders an engine order can sit on, by order code.
_ROAD_ORDERS: dict[str, tuple[VibrationSource, str]] = {
    "T1": (VibrationSource.WHEEL_TIRE, "wheel_1x"),
    "T2": (VibrationSource.WHEEL_TIRE, "wheel_2x"),
    "P1": (VibrationSource.DRIVELINE, "driveshaft_1x"),
    "P2": (VibrationSource.DRIVELINE, "driveshaft_2x"),
}

# Sensor locations away from the engine: along the propshaft and at the rear.
_AWAY_FROM_ENGINE = frozenset(
    {
        "driveshaft_tunnel",
        "rear_left_wheel",
        "rear_right_wheel",
        "rear_subframe",
        "rear_left_seat",
        "rear_center_seat",
        "rear_right_seat",
        "trunk",
    }
)


def _turns_per_wheel_turn(order_code: str | None, refs: RunReferences) -> float | None:
    """How often a wheel or propshaft order repeats per wheel turn."""
    final_drive = refs.final_drive_ratio
    if order_code in ("T1", "T2"):
        return float(order_code[1])
    if order_code in ("P1", "P2") and final_drive is not None:
        return float(order_code[1]) * final_drive
    return None


def engine_alias_gear(candidate: Finding | None, refs: RunReferences) -> float | None:
    """The gear ratio in which an engine order sits on the candidate's road-speed order.

    RPM estimated from speed assumes top gear, but the drive may have been in
    any gear: in gear ``g`` the engine's ``m``-th order repeats ``m * g * final
    drive`` times per wheel turn. When that equals the candidate's wheel or
    propshaft order for a ratio at or above the top gear's (a lower gear has a
    higher ratio), only measured RPM or a neutral coast-down tells them apart.
    Of the engine orders that fit, the gear closest to direct drive (1:1) is
    returned; ``None`` when no gear puts an engine order there.
    """
    if candidate is None or refs.rpm_source != "estimated_top_gear" or refs.electric:
        return None
    turns = _turns_per_wheel_turn(candidate.order_code, refs)
    final_drive, top_gear = refs.final_drive_ratio, refs.gear_ratio
    if turns is None or final_drive is None or top_gear is None:
        return None
    gears = [
        gear
        for order in refs.engine_orders
        if (gear := turns / (order.multiple * final_drive))
        >= top_gear * (1.0 - ORDER_TOLERANCE_REL)
    ]
    return min(gears, key=lambda gear: abs(log(gear)), default=None)


def in_gear(finding: Finding, refs: RunReferences, gear: float) -> Finding:
    """*finding* as the engine order it is in *gear*, or unchanged when it is none."""
    turns = _turns_per_wheel_turn(finding.order_code, refs)
    if turns is None or refs.final_drive_ratio is None:
        return finding
    multiple = turns / (refs.final_drive_ratio * gear)
    for order in refs.engine_orders:
        if abs(multiple - order.multiple) <= order.multiple * ORDER_TOLERANCE_REL:
            return replace(finding, suspected_source=VibrationSource.ENGINE, finding_key=order.key)
    return finding


def road_alike(finding: Finding | None, refs: RunReferences) -> str | None:
    """The road-speed order an engine order turns with in top gear, without measured RPM.

    RPM estimated from speed puts the engine's ``m``-th order at ``m * top gear
    * final drive`` turns per wheel turn. Within the order tolerance of a wheel
    or propshaft order the two are the same peaks (a six's E3 is 1.5 x top
    gear x P2), and only measured RPM through gear changes or a neutral coast-down tells
    them apart. Returns the closest such order's code, or ``None``.
    """
    if (
        finding is None
        or finding.suspected_source is not VibrationSource.ENGINE
        or refs.rpm_source != "estimated_top_gear"
        or refs.final_drive_ratio is None
        or refs.gear_ratio is None
    ):
        return None
    order = next((order for order in refs.engine_orders if order.code == finding.order_code), None)
    if order is None:
        return None
    engine_turns = order.multiple * refs.gear_ratio * refs.final_drive_ratio
    alike = [
        (abs(turns - engine_turns), code)
        for code in _ROAD_ORDERS
        if (turns := _turns_per_wheel_turn(code, refs)) is not None
        and abs(turns - engine_turns) <= engine_turns * ORDER_TOLERANCE_REL
    ]
    return min(alike)[1] if alike else None


def on_road(finding: Finding, refs: RunReferences) -> Finding:
    """*finding* as the road-speed order it turns with in top gear, or unchanged."""
    code = road_alike(finding, refs)
    if code is None:
        return finding
    source, key = _ROAD_ORDERS[code]
    return replace(finding, suspected_source=source, finding_key=key)


def road_felt_away_from_engine(
    candidate: Finding | None,
    alternative: DiagnosisAlternative | None,
    rows: Sequence[LocationAmplitudeRow],
    findings: Sequence[Finding],
) -> Finding | None:
    """The road-speed finding to name first when an engine order shares its peaks.

    Where the shake is strongest is the only evidence left: strongest at the
    rear of the car or along the propshaft points away from the engine.
    """
    if (
        candidate is None
        or alternative is None
        or candidate.suspected_source is not VibrationSource.ENGINE
        or location_code_for_label(strongest_row_location(rows) or "") not in _AWAY_FROM_ENGINE
    ):
        return None
    return next(
        (
            finding
            for finding in findings
            if finding.order_code == alternative["order_code"]
            and str(finding.suspected_source) == alternative["source"]
        ),
        None,
    )


def _engine_alike_in_top_gear(finding: Finding, refs: RunReferences) -> EngineOrder | None:
    """The engine order a road-speed order turns with in top gear (estimated RPM)."""
    if refs.rpm_source != "estimated_top_gear" or refs.electric:
        return None
    turns = _turns_per_wheel_turn(finding.order_code, refs)
    if turns is None or refs.final_drive_ratio is None or refs.gear_ratio is None:
        return None
    alike = [
        (abs(engine_turns - turns), order.multiple, order)
        for order in refs.engine_orders
        if abs((engine_turns := order.multiple * refs.gear_ratio * refs.final_drive_ratio) - turns)
        <= turns * ORDER_TOLERANCE_REL
    ]
    return min(alike)[2] if alike else None


def alternative_for(candidate: Finding | None, refs: RunReferences) -> DiagnosisAlternative | None:
    """The other source the diagnosed order may equally be, without measured RPM.

    An engine order and a wheel or propshaft order that turn at the same rhythm
    in top gear (where the estimated RPM puts the engine) are the same peaks.
    """
    if candidate is None:
        return None
    road = road_alike(candidate, refs)
    if road is not None:
        return {
            "source": str(_ROAD_ORDERS[road][0]),
            "order_code": cast(OrderCodeValue, road),
        }
    engine = _engine_alike_in_top_gear(candidate, refs)
    if engine is not None:
        return {
            "source": str(VibrationSource.ENGINE),
            "order_code": cast(OrderCodeValue, engine.code),
        }
    return None


def same_rhythm_source(
    candidate: Finding | None, alias_gear: float | None, alternative: DiagnosisAlternative | None
) -> VibrationSource | None:
    """The source not told apart from the candidate: same rhythm, no measured RPM."""
    if alternative is not None:
        return VibrationSource(alternative["source"])
    if candidate is not None and alias_gear is not None:
        return VibrationSource.ENGINE
    return None
