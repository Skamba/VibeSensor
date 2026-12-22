"""Capture readiness over the real speed service, sensor settings and registry records."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from vibesensor.domain.capture_readiness import CaptureReadiness, CaptureReadinessCheck
from vibesensor.domain.car import CarSnapshot
from vibesensor.domain.run_context import RunContextSnapshot
from vibesensor.recording.capture_readiness_evaluator import CaptureReadinessTracker
from vibesensor.recording.capture_readiness_observation import observe_capture_readiness
from vibesensor.settings.services import build_settings_services


def _active_car_snapshot() -> CarSnapshot:
    return CarSnapshot(
        car_id="car-1",
        name="Primary",
        car_type="sedan",
        aspects={
            "tire_width_mm": 255.0,
            "tire_aspect_pct": 40.0,
            "rim_in": 19.0,
            "final_drive_ratio": 3.15,
            "current_gear_ratio": 0.81,
        },
    )


@pytest.fixture
def evaluate_at(
    fake_registry, speed_rig, mutable_fake_settings
) -> Callable[[float], CaptureReadiness]:
    """Evaluate readiness at a monotonic time: a full car and one sensor on a wheel."""
    mutable_fake_settings.active_car = _active_car_snapshot()
    sensor_settings = build_settings_services().sensor_settings
    sensor_settings.assign_sensor_location("aabbccddee01", "front_left_wheel")
    tracker = CaptureReadinessTracker()

    def evaluate(now_mono: float) -> CaptureReadiness:
        return tracker.evaluate(
            observe_capture_readiness(
                registry=fake_registry,
                run_context=RunContextSnapshot(
                    analysis_settings=mutable_fake_settings.analysis_settings_snapshot(),
                    car=mutable_fake_settings.active_car_snapshot(),
                ),
                speed_provider=speed_rig.service,
                sensor_metadata_reader=sensor_settings,
                now_mono=now_mono,
            )
        )

    return evaluate


def _check(readiness: CaptureReadiness, key: str) -> CaptureReadinessCheck:
    return next(check for check in readiness.checks if check.check_key == key)


def test_steady_speed_is_advice_that_passes_after_the_dwell(evaluate_at, speed_rig) -> None:
    speed_rig.obd_reading(speed_kmh=82.8, rpm=2450.0)

    snapshots = [evaluate_at(now_mono) for now_mono in (100.0, 104.0, 108.0)]

    # Start is allowed at once; the dwell only turns the advice into a pass.
    assert all(snapshot.is_ready for snapshot in snapshots)
    first, last = (_check(snapshot, "speed_stable") for snapshot in (snapshots[0], snapshots[-1]))
    assert (first.state, first.reason_key) == ("warn", "speed_stabilizing")
    assert (last.state, last.reason_key) == ("pass", "speed_stable")
    # The one sensor has a location, but one is few.
    sensors = _check(snapshots[-1], "sensors_ready")
    assert (sensors.state, sensors.reason_key) == ("warn", "limited_sensor_coverage")


def test_a_typed_in_speed_allows_the_start(evaluate_at, speed_rig) -> None:
    speed_rig.manual(79.2)

    readiness = evaluate_at(150.0)

    assert readiness.is_ready
    reference = _check(readiness, "reference_ready")
    assert (reference.state, reference.reason_key) == ("pass", "reference_ready")
    speed = _check(readiness, "speed_stable")
    assert (speed.state, speed.reason_key) == ("pass", "speed_stable")


def test_frame_loss_blocks_start_only_above_two_percent_over_ten_seconds(
    evaluate_at, fake_registry, speed_rig
) -> None:
    # A sensor sends 10 frames a second. One lost frame warns; Start waits only
    # while more than 2 % of the last 10 s of frames went missing.
    speed_rig.obd_reading(speed_kmh=86.4, rpm=2600.0)
    active_sensor = fake_registry.get("aabbccddee01")
    assert active_sensor is not None
    evaluate_at(200.0)

    active_sensor.frames_total = 99
    active_sensor.frames_dropped = 1
    one_lost = evaluate_at(210.0)
    assert one_lost.is_ready
    check = _check(one_lost, "sensors_ready")
    assert (check.state, check.reason_key) == ("warn", "recent_frame_loss")
    assert ("frame_loss_pct", 1.0) in check.details

    active_sensor.frames_total = 197
    active_sensor.frames_dropped = 3
    two_percent = evaluate_at(219.0)
    assert two_percent.is_ready
    assert _check(two_percent, "sensors_ready").reason_key == "recent_frame_loss"

    active_sensor.frames_total = 217
    active_sensor.frames_dropped = 6
    burst = evaluate_at(221.0)
    assert not burst.is_ready
    check = _check(burst, "sensors_ready")
    assert (check.state, check.reason_key) == ("fail", "frame_loss_high")
    assert ("frames_dropped", 5) in check.details

    # The burst leaves the 10 s window: Start is available again.
    active_sensor.frames_total = 337
    recovered = evaluate_at(233.0)
    assert recovered.is_ready
    assert _check(recovered, "sensors_ready").reason_key == "limited_sensor_coverage"


def test_capture_readiness_ignores_frames_lost_to_an_expected_interruption(
    evaluate_at, fake_registry, speed_rig
) -> None:
    # A Bluetooth OBD scan starves the shared radio: the loss it causes is
    # expected and must not hold the dashboard at "Preparing".
    speed_rig.obd_reading(speed_kmh=86.4, rpm=2600.0)
    evaluate_at(200.0)
    active_sensor = fake_registry.get("aabbccddee01")
    assert active_sensor is not None
    active_sensor.frames_total = 20
    active_sensor.frames_dropped = 14
    active_sensor.expected_frames_dropped = 13

    one_real_loss = evaluate_at(204.0)
    assert one_real_loss.is_ready is False
    sensors_check = _check(one_real_loss, "sensors_ready")
    assert sensors_check.reason_key == "frame_loss_high"
    assert ("frames_dropped", 1) in sensors_check.details

    active_sensor.frames_total = 140
    active_sensor.frames_dropped = 40
    active_sensor.expected_frames_dropped = 39
    after_window = evaluate_at(216.0)
    assert _check(after_window, "sensors_ready").reason_key == "limited_sensor_coverage"


def test_an_unreliable_sensor_timing_blocks_the_start(
    evaluate_at, fake_registry, speed_rig
) -> None:
    # A sensor stamping behind real time would record rows analysis skips:
    # block the start instead of recording a run that ends empty.
    speed_rig.obd_reading(speed_kmh=86.4, rpm=2600.0)
    fake_registry.get("aabbccddee01").timing_guard.state = "timestamp_lag"

    blocked = evaluate_at(200.0)

    assert not blocked.is_ready
    check = _check(blocked, "sensors_ready")
    assert (check.state, check.reason_key) == ("fail", "sensor_timing_unreliable")
    assert dict(check.details)["timing_unreliable_sensor_count"] == 1


def test_the_start_waits_without_a_live_speed_source(evaluate_at, speed_rig) -> None:
    # GPS disabled in the config and no manual speed: nothing resolves a speed.
    speed_rig.gps.enabled = False

    readiness = evaluate_at(300.0)

    assert not readiness.is_ready
    check = _check(readiness, "reference_ready")
    assert (check.state, check.reason_key) == ("fail", "speed_source_not_live")


def test_the_start_waits_while_the_manual_fallback_is_active(evaluate_at, speed_rig) -> None:
    speed_rig.manual_fallback(79.2)

    readiness = evaluate_at(320.0)

    assert not readiness.is_ready
    check = _check(readiness, "reference_ready")
    assert (check.state, check.reason_key) == ("fail", "speed_source_fallback_active")


def test_gps_without_fix_or_manual_speed_waits_for_a_reading_without_claiming_fallback(
    evaluate_at, speed_rig
) -> None:
    # GPS selected and enabled but it has no fix; no manual speed is configured.
    speed_rig.gps_speed(None)

    status = speed_rig.service.status_snapshot()
    readiness = evaluate_at(330.0)

    assert status.fallback_active is False
    assert status.speed_source == "none"
    assert status.effective_speed_kmh is None
    assert not readiness.is_ready
    check = _check(readiness, "reference_ready")
    assert (check.state, check.reason_key) == ("fail", "speed_sample_missing")


def test_run_recorder_status_includes_capture_readiness(
    make_logger,
    fake_registry,
    speed_rig,
    mutable_fake_settings,
) -> None:
    mutable_fake_settings.active_car = _active_car_snapshot()
    speed_rig.obd_reading(speed_kmh=82.8, rpm=2500.0)
    logger = make_logger(
        registry=fake_registry,
        gps_monitor=speed_rig.service,
        settings_reader=mutable_fake_settings,
    )

    logger.status()
    logger.status()
    status = logger.status()

    assert status.capture_readiness is not None
    assert status.capture_readiness.is_ready
    assert _check(status.capture_readiness, "capture_ready").reason_key == "ready_with_warnings"
