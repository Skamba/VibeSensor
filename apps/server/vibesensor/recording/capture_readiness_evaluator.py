"""Capture readiness: the tracker that keeps rolling state, and the pure evaluation."""

from __future__ import annotations

import math

from vibesensor.analysis.constants import STEADY_SPEED_RANGE_KMH, STEADY_SPEED_STDDEV_KMH
from vibesensor.analysis.speed_profile_helpers import speed_typed_in
from vibesensor.domain.capture_readiness import (
    CaptureCapabilities,
    CaptureReadiness,
    CaptureReadinessCheck,
    CaptureReadinessPolicy,
    DrivelineCapability,
    EngineCapability,
    WheelCapability,
)
from vibesensor.domain.car import WEAK_FIELD_CONFIDENCES
from vibesensor.domain.order_reference import OrderReferenceSpec
from vibesensor.recording.capture_readiness_observation import (
    CaptureReadinessObservation,
    CaptureReadinessSensorObservation,
)
from vibesensor.recording.capture_readiness_state import (
    CaptureReadinessState,
    CaptureReadinessStateSnapshot,
    IntegrityState,
    SpeedObservation,
    is_finite_number,
)
from vibesensor.settings.order_reference_settings import order_reference_spec_from_snapshot

__all__ = ["CaptureReadinessTracker", "evaluate_capture_readiness"]

type CaptureReadinessCheckTuple = tuple[CaptureReadinessCheck, ...]


class CaptureReadinessTracker:
    """Accumulate readiness state across observations and evaluate each one."""

    def __init__(self) -> None:
        self._policy = CaptureReadinessPolicy()
        self._state = CaptureReadinessState(self._policy)

    def evaluate(self, observation: CaptureReadinessObservation) -> CaptureReadiness:
        return evaluate_capture_readiness(
            policy=self._policy,
            observation=observation,
            state=self._state.observe(observation),
        )


def evaluate_capture_readiness(
    *,
    policy: CaptureReadinessPolicy,
    observation: CaptureReadinessObservation,
    state: CaptureReadinessStateSnapshot,
) -> CaptureReadiness:
    checks: CaptureReadinessCheckTuple = (
        _sensors_check(policy, observation.active_sensors, state.integrity),
        _reference_check(policy, observation),
        _speed_check(policy, observation, state.speed_history),
    )
    is_ready = not any(check.failed for check in checks)
    overall_check = _overall_check(checks, is_ready)
    return CaptureReadiness(
        is_ready=is_ready,
        checks=(*checks, overall_check),
        capabilities=_capabilities(policy, observation),
    )


def _capabilities(
    policy: CaptureReadinessPolicy,
    observation: CaptureReadinessObservation,
) -> CaptureCapabilities | None:
    car = observation.run_context.car
    if car is None:
        return None
    spec = order_reference_spec_from_snapshot(observation.run_context.analysis_settings)
    status = car.order_reference_status
    weak_final_drive = (
        status is not None and status.final_drive_ratio_confidence in WEAK_FIELD_CONFIDENCES
    )
    weak_top_gear = (
        status is not None and status.current_gear_ratio_confidence in WEAK_FIELD_CONFIDENCES
    )
    speed = observation.speed
    manual = speed is not None and speed_typed_in(speed.source)
    wheel: WheelCapability
    driveline: DrivelineCapability
    if spec is None:
        wheel = driveline = "missing_tire"
    else:
        wheel = "manual_speed" if manual else "ok"
        if not spec.supports_driveshaft_reference:
            driveline = "missing_final_drive"
        elif manual:
            driveline = "manual_speed"
        else:
            driveline = "estimated_final_drive" if weak_final_drive else "ok"
    engine: EngineCapability
    if car.fuel_type == "EV":
        engine = "not_applicable"
    elif _obd_rpm_fresh(policy, observation):
        engine = "measured"
    elif spec is None:
        engine = "missing_tire"
    elif not spec.supports_engine_reference:
        engine = _missing_engine_ratios(spec)
    elif manual:
        engine = "manual_speed"
    elif car.fuel_type == "PHEV":
        engine = "hybrid_estimated"
    else:
        engine = "estimated_ratios" if weak_final_drive or weak_top_gear else "estimated_top_gear"
    return CaptureCapabilities(wheel=wheel, driveline=driveline, engine=engine)


def _missing_engine_ratios(spec: OrderReferenceSpec) -> EngineCapability:
    no_final_drive = not spec.supports_driveshaft_reference
    no_top_gear = not spec.has_engine_reference
    if no_final_drive and no_top_gear:
        return "missing_ratios"
    return "missing_final_drive" if no_final_drive else "missing_top_gear"


def _obd_rpm_fresh(
    policy: CaptureReadinessPolicy,
    observation: CaptureReadinessObservation,
) -> bool:
    speed, obd = observation.speed, observation.obd
    return (
        speed is not None
        and speed.source == "obd2"
        and obd is not None
        and is_finite_number(obd.rpm)
        and obd.rpm_age_s is not None
        and obd.rpm_age_s <= policy.max_obd_rpm_age_s
    )


def _sensors_check(
    policy: CaptureReadinessPolicy,
    active_sensors: tuple[CaptureReadinessSensorObservation, ...],
    integrity: IntegrityState,
) -> CaptureReadinessCheck:
    live_sensor_count = len(active_sensors)
    if live_sensor_count == 0:
        return CaptureReadinessCheck(
            check_key="sensors_ready",
            state="fail",
            reason_key="no_live_sensors",
            details=(("live_sensor_count", 0),),
        )

    unassigned_count = sum(1 for sensor in active_sensors if not sensor.location_code.strip())
    if unassigned_count > 0:
        return CaptureReadinessCheck(
            check_key="sensors_ready",
            state="fail",
            reason_key="sensor_locations_missing",
            details=(
                ("live_sensor_count", live_sensor_count),
                ("unassigned_sensor_count", unassigned_count),
            ),
        )

    loss_blocks = integrity.loss_ratio > policy.max_frame_loss_ratio
    loss_details = _integrity_details(live_sensor_count, integrity)
    if loss_blocks:
        return CaptureReadinessCheck(
            check_key="sensors_ready",
            state="fail",
            reason_key="frame_loss_high",
            details=loss_details,
        )

    timing_degraded_count = sum(1 for sensor in active_sensors if sensor.timing_degraded)
    if timing_degraded_count > 0:
        # Its timestamps fall behind real time or its sample rate is off: the
        # samples cannot be placed on the run's timeline.
        return CaptureReadinessCheck(
            check_key="sensors_ready",
            state="fail",
            reason_key="sensor_timing_unreliable",
            details=(
                ("live_sensor_count", live_sensor_count),
                ("timing_unreliable_sensor_count", timing_degraded_count),
            ),
        )

    if integrity.any_events:
        return CaptureReadinessCheck(
            check_key="sensors_ready",
            state="warn",
            reason_key="recent_frame_loss",
            details=loss_details,
        )

    if live_sensor_count < policy.low_sensor_count_warn_threshold:
        return CaptureReadinessCheck(
            check_key="sensors_ready",
            state="warn",
            reason_key="limited_sensor_coverage",
            details=(("live_sensor_count", live_sensor_count),),
        )

    return CaptureReadinessCheck(
        check_key="sensors_ready",
        state="pass",
        reason_key="sensors_ready",
        details=(("live_sensor_count", live_sensor_count),),
    )


def _integrity_details(
    live_sensor_count: int,
    integrity: IntegrityState,
) -> tuple[tuple[str, int | float | str], ...]:
    details: list[tuple[str, int | float | str]] = [
        ("live_sensor_count", live_sensor_count),
        ("frame_loss_pct", round(integrity.loss_ratio * 100.0, 1)),
    ]
    for key, value in (
        ("frames_dropped", integrity.frames_dropped),
        ("queue_overflow_drops", integrity.queue_overflow_drops),
        ("server_queue_drops", integrity.server_queue_drops),
        ("parse_errors", integrity.parse_errors),
    ):
        if value > 0:
            details.append((key, value))
    return tuple(details)


def _reference_check(
    policy: CaptureReadinessPolicy,
    observation: CaptureReadinessObservation,
) -> CaptureReadinessCheck:
    run_context = observation.run_context
    speed = observation.speed
    obd = observation.obd
    if not run_context.has_car_context:
        return CaptureReadinessCheck(
            check_key="reference_ready",
            state="fail",
            reason_key="active_car_missing",
        )

    if speed is None:
        return CaptureReadinessCheck(
            check_key="reference_ready",
            state="fail",
            reason_key="speed_source_missing",
        )

    speed_source = speed.source
    effective_speed_kmh = speed.speed_kmh
    if speed_source == "manual":
        if (
            not is_finite_number(effective_speed_kmh)
            or effective_speed_kmh is None
            or effective_speed_kmh <= 0.0
        ):
            return CaptureReadinessCheck(
                check_key="reference_ready",
                state="fail",
                reason_key="speed_sample_missing",
                details=(("speed_source", speed_source),),
            )
        return CaptureReadinessCheck(
            check_key="reference_ready",
            state="pass",
            reason_key="reference_ready",
            details=(
                ("speed_source", speed_source),
                ("speed_kmh", round(effective_speed_kmh, 2)),
            ),
        )

    if speed.fallback_active:
        return CaptureReadinessCheck(
            check_key="reference_ready",
            state="fail",
            reason_key="speed_source_fallback_active",
            details=(("speed_source", speed_source),),
        )

    if speed_source not in policy.live_speed_sources:
        # A chosen, enabled live source that resolves to no speed (GPS without a fix,
        # OBD-II without samples, no manual fallback) is waiting for a reading.
        return CaptureReadinessCheck(
            check_key="reference_ready",
            state="fail",
            reason_key=(
                "speed_sample_missing" if speed.live_source_selected else "speed_source_not_live"
            ),
            details=(("speed_source", speed_source),),
        )

    last_update_age_s = speed.age_s
    if last_update_age_s is None or last_update_age_s > policy.max_speed_age_s:
        return CaptureReadinessCheck(
            check_key="reference_ready",
            state="fail",
            reason_key="speed_sample_stale",
            details=(
                ("speed_source", speed_source),
                ("last_update_age_s", round(last_update_age_s or 0.0, 2)),
            ),
        )

    # A live reading of 0 km/h is valid: the car may be parked when the run starts.
    if (
        not is_finite_number(effective_speed_kmh)
        or effective_speed_kmh is None
        or effective_speed_kmh < 0.0
    ):
        return CaptureReadinessCheck(
            check_key="reference_ready",
            state="fail",
            reason_key="speed_sample_missing",
            details=(("speed_source", speed_source),),
        )

    # An EV has no engine RPM to wait for; many EVs do not report it at all.
    electric = run_context.car is not None and run_context.car.fuel_type == "EV"
    if speed_source == "obd2" and not electric:
        if obd is None or not is_finite_number(obd.rpm):
            return CaptureReadinessCheck(
                check_key="reference_ready",
                state="fail",
                reason_key="obd_rpm_missing",
                details=(("speed_source", speed_source),),
            )
        rpm_age_s = obd.rpm_age_s
        if rpm_age_s is None or rpm_age_s > policy.max_obd_rpm_age_s:
            return CaptureReadinessCheck(
                check_key="reference_ready",
                state="fail",
                reason_key="obd_rpm_stale",
                details=(
                    ("speed_source", speed_source),
                    ("rpm_sample_age_s", round(rpm_age_s or 0.0, 2)),
                ),
            )

    return CaptureReadinessCheck(
        check_key="reference_ready",
        state="pass",
        reason_key="reference_ready",
        details=(
            ("speed_source", speed_source),
            ("speed_kmh", round(speed.speed_kmh or 0.0, 2)),
            ("last_update_age_s", round(last_update_age_s or 0.0, 2)),
        ),
    )


def _speed_check(
    policy: CaptureReadinessPolicy,
    observation: CaptureReadinessObservation,
    speed_history: tuple[SpeedObservation, ...],
) -> CaptureReadinessCheck:
    """Steady-speed advice for the guided hold step; it warns but never blocks.

    A run may start while parked and cover pulling away and low speeds; the
    run analysis ignores standstill.
    """
    speed = observation.speed
    if speed is None:
        return CaptureReadinessCheck(
            check_key="speed_stable",
            state="warn",
            reason_key="speed_sample_missing",
        )

    speed_source = speed.source
    speed_kmh = speed.speed_kmh
    if speed_source == "manual":
        if not is_finite_number(speed_kmh) or speed_kmh is None:
            return CaptureReadinessCheck(
                check_key="speed_stable",
                state="warn",
                reason_key="speed_sample_missing",
                details=(("speed_source", speed_source),),
            )
        if speed_kmh < policy.min_ready_speed_kmh:
            return CaptureReadinessCheck(
                check_key="speed_stable",
                state="warn",
                reason_key="speed_too_low",
                details=(
                    ("speed_kmh", round(speed_kmh, 2)),
                    ("minimum_speed_kmh", policy.min_ready_speed_kmh),
                ),
            )
        return CaptureReadinessCheck(
            check_key="speed_stable",
            state="pass",
            reason_key="speed_stable",
            details=(
                ("speed_kmh", round(speed_kmh, 2)),
                ("mean_speed_kmh", round(speed_kmh, 2)),
                ("range_kmh", 0.0),
                ("dwell_elapsed_s", policy.stable_speed_dwell_s),
            ),
        )

    if (
        speed_source not in policy.live_speed_sources
        or speed.fallback_active
        or speed.age_s is None
        or speed.age_s > policy.max_speed_age_s
        or not is_finite_number(speed_kmh)
    ):
        return CaptureReadinessCheck(
            check_key="speed_stable",
            state="warn",
            reason_key="speed_sample_missing",
            details=(("speed_source", speed_source),),
        )

    assert speed_kmh is not None
    if speed_kmh < policy.min_ready_speed_kmh:
        return CaptureReadinessCheck(
            check_key="speed_stable",
            state="warn",
            reason_key="speed_too_low",
            details=(
                ("speed_kmh", round(speed_kmh, 2)),
                ("minimum_speed_kmh", policy.min_ready_speed_kmh),
            ),
        )

    if len(speed_history) < 2:
        return CaptureReadinessCheck(
            check_key="speed_stable",
            state="warn",
            reason_key="speed_stabilizing",
            details=(
                ("speed_kmh", round(speed_kmh, 2)),
                ("dwell_remaining_s", policy.stable_speed_dwell_s),
            ),
        )

    dwell_observed_s = max(
        0.0,
        observation.observed_at_mono_s - speed_history[0].observed_at_mono_s,
    )
    dwell_remaining_s = max(0.0, policy.stable_speed_dwell_s - dwell_observed_s)
    mean_speed_kmh = sum(observed.speed_kmh for observed in speed_history) / len(speed_history)
    range_kmh = max(observed.speed_kmh for observed in speed_history) - min(
        observed.speed_kmh for observed in speed_history
    )
    stddev_kmh = _stddev(tuple(observed.speed_kmh for observed in speed_history))

    if dwell_observed_s < policy.stable_speed_dwell_s:
        return CaptureReadinessCheck(
            check_key="speed_stable",
            state="warn",
            reason_key="speed_stabilizing",
            details=(
                ("speed_kmh", round(speed_kmh, 2)),
                ("dwell_remaining_s", round(dwell_remaining_s, 1)),
            ),
        )

    if range_kmh > STEADY_SPEED_RANGE_KMH or stddev_kmh > STEADY_SPEED_STDDEV_KMH:
        return CaptureReadinessCheck(
            check_key="speed_stable",
            state="warn",
            reason_key="speed_variation_high",
            details=(
                ("mean_speed_kmh", round(mean_speed_kmh, 2)),
                ("range_kmh", round(range_kmh, 2)),
                ("stddev_kmh", round(stddev_kmh, 2)),
            ),
        )

    return CaptureReadinessCheck(
        check_key="speed_stable",
        state="pass",
        reason_key="speed_stable",
        details=(
            ("speed_kmh", round(speed_kmh, 2)),
            ("mean_speed_kmh", round(mean_speed_kmh, 2)),
            ("range_kmh", round(range_kmh, 2)),
            ("dwell_elapsed_s", round(dwell_observed_s, 1)),
        ),
    )


def _overall_check(
    checks: CaptureReadinessCheckTuple,
    is_ready: bool,
) -> CaptureReadinessCheck:
    if not is_ready:
        blocking_check = next(check for check in checks if check.failed)
        return CaptureReadinessCheck(
            check_key="capture_ready",
            state="fail",
            reason_key="capture_blocked",
            details=(("blocking_check", blocking_check.check_key),),
        )
    if any(check.warning for check in checks):
        warning_check = next(check for check in checks if check.warning)
        return CaptureReadinessCheck(
            check_key="capture_ready",
            state="warn",
            reason_key="ready_with_warnings",
            details=(("warning_check", warning_check.check_key),),
        )
    return CaptureReadinessCheck(
        check_key="capture_ready",
        state="pass",
        reason_key="capture_ready",
    )


def _stddev(values: tuple[float, ...]) -> float:
    if len(values) < 2:
        return 0.0
    mean_value = sum(values) / len(values)
    variance = sum((value - mean_value) ** 2 for value in values) / len(values)
    return math.sqrt(variance)
