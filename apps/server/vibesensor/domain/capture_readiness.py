"""Backend-owned live pre-record capture readiness state."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from vibesensor.domain.car import ReferenceProvenance, reference_is_estimate
from vibesensor.domain.vehicle_configuration import VehicleFuelType

__all__ = [
    "CaptureCapabilities",
    "CaptureReadiness",
    "CaptureReadinessCheck",
    "CaptureReadinessDetailValue",
    "CaptureReadinessPolicy",
    "DrivelineCapability",
    "EngineCapability",
    "ReadinessCheckKey",
    "ReadinessReason",
    "WheelCapability",
    "capture_capabilities",
]

type CaptureReadinessDetailValue = int | float | str
type ReadinessCheckKey = Literal[
    "sensors_ready", "reference_ready", "speed_stable", "capture_ready"
]
"""The three checks in the order they are evaluated, then the overall verdict."""
type ReadinessReason = Literal[
    # sensors_ready
    "sensors_ready",
    "no_live_sensors",
    "sensor_locations_missing",
    "frame_loss_high",
    "sensor_timing_unreliable",
    "recent_frame_loss",
    "limited_sensor_coverage",
    # reference_ready
    "reference_ready",
    "active_car_missing",
    "speed_source_missing",
    "speed_source_not_live",
    "speed_source_fallback_active",
    "speed_sample_missing",
    "speed_sample_stale",
    "obd_rpm_missing",
    "obd_rpm_stale",
    # speed_stable
    "speed_stable",
    "speed_too_low",
    "speed_stabilizing",
    "speed_variation_high",
    # capture_ready
    "capture_ready",
    "capture_blocked",
    "ready_with_warnings",
]
"""Why a check has its state; the UI words each one (``readiness.ts``)."""
type WheelCapability = Literal["ok", "missing_tire", "manual_speed"]
type DrivelineCapability = Literal[
    "ok", "estimated_final_drive", "missing_final_drive", "missing_tire", "manual_speed"
]
type EngineCapability = Literal[
    "measured",
    "estimated_top_gear",
    "hybrid_estimated",
    "estimated_ratios",
    "missing_tire",
    "missing_final_drive",
    "missing_top_gear",
    "missing_ratios",
    "manual_speed",
    "not_applicable",
]


@dataclass(frozen=True, slots=True)
class CaptureReadinessCheck:
    """One checklist item inside the live capture-readiness evaluation."""

    check_key: ReadinessCheckKey
    state: Literal["pass", "warn", "fail"]
    reason_key: ReadinessReason | None = None
    details: tuple[tuple[str, CaptureReadinessDetailValue], ...] = ()

    @property
    def failed(self) -> bool:
        return self.state == "fail"

    @property
    def warning(self) -> bool:
        return self.state == "warn"

    @property
    def details_dict(self) -> dict[str, CaptureReadinessDetailValue]:
        return dict(self.details)


@dataclass(frozen=True, slots=True)
class CaptureCapabilities:
    """Which order families the run can test (never blocks capture).

    ``capture_capabilities`` is the rule, shared with the post-run source
    checks and the car pages: ``wheel`` needs the tire size,
    ``driveline`` also the final drive (``estimated_final_drive`` when it is a
    weak library value), and ``engine`` is ``measured`` with fresh OBD-II RPM,
    else estimated from speed assuming top gear (``estimated_ratios`` when the
    final drive or top gear is a weak library value). Without OBD-II, a missing
    reference is named: ``missing_tire`` first, then ``missing_final_drive``,
    ``missing_top_gear``, or ``missing_ratios`` for both. A typed-in speed makes
    every family ``manual_speed``: order matching then holds only at that speed.
    An EV's engine is ``not_applicable`` (its motor is the driveline order); a
    plug-in hybrid's estimated engine check is ``hybrid_estimated``, because the
    engine may be off while it drives electrically.
    """

    wheel: WheelCapability
    driveline: DrivelineCapability
    engine: EngineCapability


def capture_capabilities(
    *,
    tire: ReferenceProvenance,
    final_drive: ReferenceProvenance,
    top_gear: ReferenceProvenance,
    fuel_type: VehicleFuelType | None,
    manual_speed: bool = False,
    rpm_measured: bool = False,
) -> CaptureCapabilities:
    """What a car's references let a run test (the rule ``CaptureCapabilities`` states).

    The one owner of that rule: the live readiness passes the run's speed
    source and OBD-II state, the post-run source checks the run's
    (``analysis/diagnosis/source_checks.py``), and the UI's car pages read the table generated
    from this function for a car alone (``carCaptureCapabilities`` in
    ``apps/ui/src/constants.ts``). *fuel_type* ``None`` is a combustion engine.
    """
    no_tire = tire == "missing"
    no_final_drive = final_drive == "missing"
    no_top_gear = top_gear == "missing"
    weak_final_drive = reference_is_estimate(final_drive)
    weak_top_gear = reference_is_estimate(top_gear)
    wheel: WheelCapability
    driveline: DrivelineCapability
    if no_tire:
        wheel = driveline = "missing_tire"
    else:
        wheel = "manual_speed" if manual_speed else "ok"
        if no_final_drive:
            driveline = "missing_final_drive"
        elif manual_speed:
            driveline = "manual_speed"
        else:
            driveline = "estimated_final_drive" if weak_final_drive else "ok"
    engine: EngineCapability
    if fuel_type == "EV":
        engine = "not_applicable"
    elif rpm_measured:
        engine = "measured"
    elif no_tire:
        engine = "missing_tire"
    elif no_final_drive and no_top_gear:
        engine = "missing_ratios"
    elif no_final_drive:
        engine = "missing_final_drive"
    elif no_top_gear:
        engine = "missing_top_gear"
    elif manual_speed:
        engine = "manual_speed"
    elif fuel_type == "PHEV":
        engine = "hybrid_estimated"
    else:
        engine = "estimated_ratios" if weak_final_drive or weak_top_gear else "estimated_top_gear"
    return CaptureCapabilities(wheel=wheel, driveline=driveline, engine=engine)


@dataclass(frozen=True, slots=True)
class CaptureReadiness:
    """Full readiness result used by the recording status surface."""

    is_ready: bool
    checks: tuple[CaptureReadinessCheck, ...] = ()
    capabilities: CaptureCapabilities | None = None
    """``None`` without an active car."""


@dataclass(frozen=True, slots=True)
class CaptureReadinessPolicy:
    """Thresholds and source rules for live capture-readiness evaluation."""

    min_ready_speed_kmh: float = 20.0
    max_speed_age_s: float = 2.0
    max_obd_rpm_age_s: float = 1.0
    stable_speed_dwell_s: float = 8.0
    integrity_window_s: float = 10.0
    max_frame_loss_ratio: float = 0.02
    """Above this share of frames lost over the integrity window, Start waits.

    Below it a loss is a warning only: Wi-Fi drops an occasional datagram, and
    one lost frame used to block Start for 10 s (on the bench about 15 % of the
    time; a sensor in a wheel arch drops more).
    """
    low_sensor_count_warn_threshold: int = 3
    live_speed_sources: tuple[str, ...] = field(default_factory=lambda: ("gps", "obd2"))
