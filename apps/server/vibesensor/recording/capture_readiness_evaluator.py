"""Capture readiness: the tracker that keeps rolling state, and the pure evaluation."""

from __future__ import annotations

import statistics
from functools import partial
from typing import Literal

from vibesensor.analysis.constants import STEADY_SPEED_RANGE_KMH, STEADY_SPEED_STDDEV_KMH
from vibesensor.analysis.speed_profile_helpers import speed_typed_in
from vibesensor.domain.capture_readiness import (
    CaptureCapabilities,
    CaptureReadiness,
    CaptureReadinessCheck,
    CaptureReadinessDetailValue,
    CaptureReadinessPolicy,
    ReadinessCheckKey,
    ReadinessReason,
    capture_capabilities,
)
from vibesensor.domain.car import reference_provenance
from vibesensor.domain.order_reference import order_reference_spec_from_snapshot
from vibesensor.recording.capture_readiness_observation import (
    CaptureReadinessObservation,
    CaptureReadinessSensorObservation,
)
from vibesensor.recording.capture_readiness_state import (
    CaptureReadinessState,
    CaptureReadinessStateSnapshot,
    IntegrityState,
    SpeedObservation,
)

__all__ = ["CaptureReadinessTracker", "evaluate_capture_readiness"]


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
    checks = (
        _sensors_check(policy, observation.active_sensors, state.integrity),
        _reference_check(policy, observation),
        _speed_check(policy, observation, state.speed_history),
    )
    return CaptureReadiness(
        is_ready=not any(check.failed for check in checks),
        checks=(*checks, _overall_check(checks)),
        capabilities=_capabilities(policy, observation),
    )


def _check(
    check_key: ReadinessCheckKey,
    state: Literal["pass", "warn", "fail"],
    reason_key: ReadinessReason,
    **details: CaptureReadinessDetailValue,
) -> CaptureReadinessCheck:
    return CaptureReadinessCheck(check_key, state, reason_key, tuple(details.items()))


def _capabilities(
    policy: CaptureReadinessPolicy,
    observation: CaptureReadinessObservation,
) -> CaptureCapabilities | None:
    car = observation.run_context.car
    if car is None:
        return None
    spec = order_reference_spec_from_snapshot(observation.run_context.analysis_settings)
    status = car.order_reference_status
    speed = observation.speed
    return capture_capabilities(
        tire=reference_provenance(
            None if spec is None else spec.tire_circumference_m,
            status.tire_dimensions_confidence if status is not None else None,
        ),
        final_drive=reference_provenance(
            spec.final_drive_ratio
            if spec is not None and spec.supports_driveshaft_reference
            else None,
            status.final_drive_ratio_confidence if status is not None else None,
        ),
        top_gear=reference_provenance(
            spec.current_gear_ratio if spec is not None and spec.has_engine_reference else None,
            status.current_gear_ratio_confidence if status is not None else None,
        ),
        fuel_type=car.fuel_type,
        manual_speed=speed_typed_in(speed.source),
        rpm_measured=_obd_rpm_fresh(policy, observation),
    )


def _obd_rpm_fresh(
    policy: CaptureReadinessPolicy,
    observation: CaptureReadinessObservation,
) -> bool:
    obd = observation.obd
    return (
        observation.speed.source == "obd2"
        and obd.rpm is not None
        and obd.rpm_age_s is not None
        and obd.rpm_age_s <= policy.max_obd_rpm_age_s
    )


def _sensors_check(
    policy: CaptureReadinessPolicy,
    active_sensors: tuple[CaptureReadinessSensorObservation, ...],
    integrity: IntegrityState,
) -> CaptureReadinessCheck:
    live_count = len(active_sensors)
    check = partial(_check, "sensors_ready")
    if live_count == 0:
        return check("fail", "no_live_sensors", live_sensor_count=0)

    unassigned_count = sum(not sensor.location_code.strip() for sensor in active_sensors)
    if unassigned_count:
        return check(
            "fail",
            "sensor_locations_missing",
            live_sensor_count=live_count,
            unassigned_sensor_count=unassigned_count,
        )

    loss_details: dict[str, CaptureReadinessDetailValue] = {
        "live_sensor_count": live_count,
        "frame_loss_pct": round(integrity.loss_ratio * 100.0, 1),
        **integrity.loss_events,
    }
    if integrity.loss_ratio > policy.max_frame_loss_ratio:
        return check("fail", "frame_loss_high", **loss_details)

    timing_degraded_count = sum(sensor.timing_degraded for sensor in active_sensors)
    if timing_degraded_count:
        # Its timestamps fall behind real time or its sample rate is off: the
        # samples cannot be placed on the run's timeline.
        return check(
            "fail",
            "sensor_timing_unreliable",
            live_sensor_count=live_count,
            timing_unreliable_sensor_count=timing_degraded_count,
        )

    if integrity.loss_events:
        return check("warn", "recent_frame_loss", **loss_details)
    if live_count < policy.low_sensor_count_warn_threshold:
        return check("warn", "limited_sensor_coverage", live_sensor_count=live_count)
    return check("pass", "sensors_ready", live_sensor_count=live_count)


def _reference_check(
    policy: CaptureReadinessPolicy,
    observation: CaptureReadinessObservation,
) -> CaptureReadinessCheck:
    car = observation.run_context.car
    speed, obd = observation.speed, observation.obd
    if car is None:
        return _check("reference_ready", "fail", "active_car_missing")

    check = partial(_check, "reference_ready", speed_source=speed.source)
    if speed.source == "manual":
        if speed.speed_kmh is None or speed.speed_kmh <= 0.0:
            return check("fail", "speed_sample_missing")
        return check("pass", "reference_ready", speed_kmh=round(speed.speed_kmh, 2))

    if speed.fallback_active:
        return check("fail", "speed_source_fallback_active")
    if speed.source not in policy.live_speed_sources:
        # A chosen, enabled live source that resolves to no speed (GPS without a fix,
        # OBD-II without samples, no manual fallback) is waiting for a reading.
        return check(
            "fail",
            "speed_sample_missing" if speed.live_source_selected else "speed_source_not_live",
        )
    if speed.age_s is None or speed.age_s > policy.max_speed_age_s:
        return check("fail", "speed_sample_stale", last_update_age_s=round(speed.age_s or 0.0, 2))
    # A live reading of 0 km/h is valid: the car may be parked when the run starts.
    if speed.speed_kmh is None or speed.speed_kmh < 0.0:
        return check("fail", "speed_sample_missing")

    # An EV has no engine RPM to wait for; many EVs do not report it at all.
    if speed.source == "obd2" and car.fuel_type != "EV":
        if obd.rpm is None:
            return check("fail", "obd_rpm_missing")
        if obd.rpm_age_s is None or obd.rpm_age_s > policy.max_obd_rpm_age_s:
            return check("fail", "obd_rpm_stale", rpm_sample_age_s=round(obd.rpm_age_s or 0.0, 2))

    return check(
        "pass",
        "reference_ready",
        speed_kmh=round(speed.speed_kmh, 2),
        last_update_age_s=round(speed.age_s, 2),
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
    check = partial(_check, "speed_stable")
    speed = observation.speed
    typed_in = speed.source == "manual"
    speed_kmh = speed.speed_kmh if typed_in else speed.fresh_live_kmh(policy)
    if speed_kmh is None:
        return check("warn", "speed_sample_missing", speed_source=speed.source)
    if speed_kmh < policy.min_ready_speed_kmh:
        return check(
            "warn",
            "speed_too_low",
            speed_kmh=round(speed_kmh, 2),
            minimum_speed_kmh=policy.min_ready_speed_kmh,
        )

    if typed_in:
        # A typed-in speed is steady from the start.
        speeds, dwell_s = [speed_kmh], policy.stable_speed_dwell_s
    else:
        speeds = [observed.speed_kmh for observed in speed_history]
        dwell_s = (
            observation.observed_at_mono_s - speed_history[0].observed_at_mono_s
            if speed_history
            else 0.0
        )
    if dwell_s < policy.stable_speed_dwell_s:
        return check(
            "warn",
            "speed_stabilizing",
            speed_kmh=round(speed_kmh, 2),
            dwell_remaining_s=round(policy.stable_speed_dwell_s - dwell_s, 1),
        )

    mean_kmh, range_kmh = statistics.fmean(speeds), max(speeds) - min(speeds)
    stddev_kmh = statistics.pstdev(speeds)
    if range_kmh > STEADY_SPEED_RANGE_KMH or stddev_kmh > STEADY_SPEED_STDDEV_KMH:
        return check(
            "warn",
            "speed_variation_high",
            mean_speed_kmh=round(mean_kmh, 2),
            range_kmh=round(range_kmh, 2),
            stddev_kmh=round(stddev_kmh, 2),
        )
    return check(
        "pass",
        "speed_stable",
        speed_kmh=round(speed_kmh, 2),
        mean_speed_kmh=round(mean_kmh, 2),
        range_kmh=round(range_kmh, 2),
        dwell_elapsed_s=round(dwell_s, 1),
    )


def _overall_check(checks: tuple[CaptureReadinessCheck, ...]) -> CaptureReadinessCheck:
    for check in checks:
        if check.failed:
            return _check(
                "capture_ready", "fail", "capture_blocked", blocking_check=check.check_key
            )
    for check in checks:
        if check.warning:
            return _check(
                "capture_ready", "warn", "ready_with_warnings", warning_check=check.check_key
            )
    return _check("capture_ready", "pass", "capture_ready")
