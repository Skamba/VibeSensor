from __future__ import annotations

from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.capture_readiness import CaptureReadinessPolicy
from vibesensor.domain.run_context import RunContextSnapshot
from vibesensor.recording.capture_readiness_observation import (
    CaptureReadinessObdObservation,
    CaptureReadinessObservation,
    CaptureReadinessSensorObservation,
    CaptureReadinessSpeedObservation,
)
from vibesensor.recording.capture_readiness_state import CaptureReadinessState


def _sensor(
    *,
    location_code: str = "front_left_wheel",
    frames_dropped: int = 0,
    frames_received: int = 0,
) -> CaptureReadinessSensorObservation:
    return CaptureReadinessSensorObservation(
        sensor_id="sensor-1",
        location_code=location_code,
        frames_received=frames_received,
        frames_dropped=frames_dropped,
        queue_overflow_drops=0,
        server_queue_drops=0,
        parse_errors=0,
    )


def _observation(
    at: float,
    sensor: CaptureReadinessSensorObservation,
    *,
    speed_kmh: float | None = None,
    source: str = "gps",
) -> CaptureReadinessObservation:
    return CaptureReadinessObservation(
        observed_at_mono_s=at,
        active_sensors=(sensor,),
        run_context=RunContextSnapshot(analysis_settings=AnalysisSettingsSnapshot(), car=None),
        speed=CaptureReadinessSpeedObservation(
            source=source,
            speed_kmh=speed_kmh,
            age_s=0.1,
            fallback_active=False,
            live_source_selected=source != "manual",
        ),
        obd=CaptureReadinessObdObservation(rpm=None, rpm_age_s=None),
    )


def test_capture_readiness_state_sums_frame_counts_over_the_integrity_window() -> None:
    state = CaptureReadinessState(
        CaptureReadinessPolicy(integrity_window_s=10.0, stable_speed_dwell_s=8.0)
    )

    def observe(at: float, *, received: int, dropped: int):
        return state.observe(
            _observation(at, _sensor(frames_received=received, frames_dropped=dropped))
        ).integrity

    assert not observe(100.0, received=1000, dropped=5).loss_events
    loss = observe(104.0, received=1038, dropped=7)
    assert (loss.frames_received, loss.frames_dropped) == (38, 2)
    assert loss.loss_ratio == 0.05
    later = observe(110.0, received=1098, dropped=7)
    assert (later.frames_received, later.frames_dropped) == (98, 2)
    expired = observe(114.5, received=1143, dropped=7)
    assert (expired.frames_received, expired.frames_dropped, expired.loss_events) == (
        105,
        0,
        {},
    )


def test_capture_readiness_state_clears_speed_history_when_sample_is_invalid() -> None:
    state = CaptureReadinessState(
        CaptureReadinessPolicy(integrity_window_s=10.0, stable_speed_dwell_s=8.0)
    )
    sensor = _sensor()

    first = state.observe(_observation(100.0, sensor, speed_kmh=80.0))
    second = state.observe(_observation(104.0, sensor, speed_kmh=82.0))
    reset = state.observe(_observation(108.0, sensor, speed_kmh=None))

    assert len(first.speed_history) == 1
    assert len(second.speed_history) == 2
    assert reset.speed_history == ()


def test_capture_readiness_state_keeps_no_speed_history_from_a_typed_in_speed() -> None:
    state = CaptureReadinessState(CaptureReadinessPolicy())

    snapshot = state.observe(_observation(100.0, _sensor(), speed_kmh=80.0, source="manual"))

    assert snapshot.speed_history == ()


def test_the_speed_history_spans_the_dwell_when_readings_do_not_land_on_it() -> None:
    policy = CaptureReadinessPolicy(stable_speed_dwell_s=8.0)
    state = CaptureReadinessState(policy)

    for index in range(30):
        now_s = 100.0 + 1.01 * index
        history = state.observe(_observation(now_s, _sensor(), speed_kmh=80.0)).speed_history

    assert 8.0 <= now_s - history[0].observed_at_mono_s < 8.0 + 1.01
