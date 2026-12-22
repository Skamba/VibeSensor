"""The health verdict judged directly from runtime state, without the HTTP response."""

from __future__ import annotations

import pytest
from test_support.power import unknown_power

from vibesensor.health.state import RuntimeHealthState
from vibesensor.health.verdict import (
    HealthVerdict,
    SubsystemHealth,
    evaluate_health,
    recent_data_loss_reasons,
)
from vibesensor.ingest.diagnostics import RawCaptureRuntimeSnapshot
from vibesensor.ingest.sensor_timing import SensorTimingGuard
from vibesensor.live.processing_loop import ProcessingHealth, ProcessingLoopState
from vibesensor.power.monitor import PowerSnapshot
from vibesensor.recording.status_reporting import RunRecorderHealthSnapshot

_NO_RECENT_LOSS = {
    "frame_loss_sensors": 0,
    "buffer_overflow_drops": 0,
    "queue_overflow_drops": 0,
    "server_queue_drops": 0,
    "parse_errors": 0,
}


def _persistence(**overrides: object) -> RunRecorderHealthSnapshot:
    snapshot = {
        "write_error": None,
        "samples_dropped": 0,
        "analyzing_run_count": 0,
        "last_completed_run_error": None,
    }
    return {**snapshot, **overrides}  # type: ignore[return-value]


def _ready() -> RuntimeHealthState:
    health_state = RuntimeHealthState()
    health_state.mark_ready()
    return health_state


def _evaluate(
    *,
    health_state: RuntimeHealthState | None = None,
    loop_state: ProcessingLoopState | None = None,
    recent_loss: dict[str, int] | None = None,
    persistence: RunRecorderHealthSnapshot | None = None,
    sensor_timing_states: set[str] | None = None,
    raw_capture: RawCaptureRuntimeSnapshot | None = None,
    root_side_outdated: bool = False,
    sensor_firmware_outdated: bool = False,
    power: PowerSnapshot | None = None,
) -> HealthVerdict:
    return evaluate_health(
        health_state=_ready() if health_state is None else health_state,
        loop_state=ProcessingLoopState() if loop_state is None else loop_state,
        recent_loss=_NO_RECENT_LOSS if recent_loss is None else recent_loss,
        persistence=_persistence() if persistence is None else persistence,
        sensor_timing_states=set() if sensor_timing_states is None else sensor_timing_states,
        raw_capture=RawCaptureRuntimeSnapshot() if raw_capture is None else raw_capture,
        root_side_outdated=root_side_outdated,
        sensor_firmware_outdated=sensor_firmware_outdated,
        power=unknown_power() if power is None else power,
    )


def test_a_ready_idle_system_is_ok_with_every_subsystem_ready() -> None:
    verdict = _evaluate()

    assert verdict.status == "ok"
    assert verdict.degradation_reasons == []
    assert set(verdict.subsystems) == {
        "runtime",
        "database",
        "processing",
        "ingest",
        "raw_capture",
        "recorder",
        "post_analysis",
        "websocket",
        "updates",
        "firmware",
        "hotspot_network",
        "root_side",
        "power",
    }
    assert all(subsystem == SubsystemHealth() for subsystem in verdict.subsystems.values())


def test_a_server_still_starting_is_degraded() -> None:
    verdict = _evaluate(health_state=RuntimeHealthState())

    assert verdict.status == "degraded"
    assert verdict.degradation_reasons == ["startup_state:starting"]
    assert verdict.subsystems["runtime"] == SubsystemHealth("unhealthy", ["startup_not_ready"])


def test_a_warning_alone_is_warn_and_an_error_makes_it_degraded() -> None:
    warned = _ready()
    warned.startup_warnings.append("low disk space")
    assert _evaluate(health_state=warned).status == "warn"

    warned.record_task_failure("gps-speed", "boom")
    verdict = _evaluate(health_state=warned)

    assert verdict.status == "degraded"
    assert verdict.degradation_reasons == ["background_task_failures", "startup_warnings"]
    assert verdict.subsystems["runtime"] == SubsystemHealth(
        "unhealthy", ["background_task_failures", "startup_warnings"]
    )


@pytest.mark.parametrize(
    ("inputs", "status", "reason", "subsystem", "health", "code"),
    [
        (
            {"health_state": {"startup_state": "failed", "startup_error": "boom"}},
            "degraded",
            "startup_error",
            "runtime",
            "unhealthy",
            "startup_error",
        ),
        (
            {"health_state": {"db_corruption_detected": True}},
            "degraded",
            "db_corruption_detected",
            "database",
            "unhealthy",
            "db_corruption_detected",
        ),
        (
            {"loop_state": {"processing_state": ProcessingHealth.FATAL}},
            "degraded",
            f"processing_state:{ProcessingHealth.FATAL}",
            "processing",
            "unhealthy",
            "processing_state_not_ok",
        ),
        (
            {"loop_state": {"processing_failure_count": 3}},
            "warn",
            "processing_failures",
            "processing",
            "degraded",
            "processing_failures",
        ),
        (
            {"loop_state": {"last_failure_category": "io_error"}},
            "warn",
            "processing_failure:io_error",
            "processing",
            "degraded",
            "processing_failure_category",
        ),
        (
            {"loop_state": {"sample_rate_mismatch_logged": {"sensor_a"}}},
            "warn",
            "sample_rate_mismatch",
            "processing",
            "degraded",
            "sample_rate_mismatch",
        ),
        (
            {"loop_state": {"frame_size_mismatch_logged": {"sensor_b"}}},
            "warn",
            "frame_size_mismatch",
            "processing",
            "degraded",
            "frame_size_mismatch",
        ),
        (
            {"persistence": {"samples_dropped": 10}},
            "warn",
            "persistence_samples_dropped",
            "recorder",
            "degraded",
            "persistence_samples_dropped",
        ),
        (
            {"persistence": {"last_completed_run_error": "boom"}},
            "warn",
            "last_analysis_failed",
            "post_analysis",
            "unhealthy",
            "last_analysis_failed",
        ),
    ],
)
def test_single_condition(
    inputs: dict[str, dict[str, object]],
    status: str,
    reason: str,
    subsystem: str,
    health: str,
    code: str,
) -> None:
    health_state = _ready()
    for name, value in inputs.get("health_state", {}).items():
        setattr(health_state, name, value)

    verdict = _evaluate(
        health_state=health_state,
        loop_state=ProcessingLoopState(**inputs.get("loop_state", {})),
        persistence=_persistence(**inputs.get("persistence", {})),
    )

    assert verdict.status == status
    assert reason in verdict.degradation_reasons
    assert verdict.subsystems[subsystem].status == health
    assert code in verdict.subsystems[subsystem].reason_codes


def test_a_quarantined_history_db_degrades_only_the_database_subsystem() -> None:
    """Going back to the previous version cannot bring the history back, so status stays ok."""
    health_state = _ready()
    health_state.history_db_quarantined = ["history.newer-schema-v16-20261129T120000Z"]

    verdict = _evaluate(health_state=health_state)

    assert verdict.status == "ok"
    assert verdict.degradation_reasons == []
    assert verdict.subsystems["database"] == SubsystemHealth("degraded", ["history_db_quarantined"])


def test_conditions_outside_the_servers_control_stay_out_of_the_status() -> None:
    power = unknown_power()
    power["undervoltage_seen"] = True
    power["hottest_state_seen"] = "hot"

    verdict = _evaluate(root_side_outdated=True, sensor_firmware_outdated=True, power=power)

    assert verdict.status == "ok"
    assert verdict.subsystems["root_side"].reason_codes == ["root_side_outdated"]
    assert verdict.subsystems["firmware"].reason_codes == ["sensor_firmware_outdated"]
    assert verdict.subsystems["power"] == SubsystemHealth(
        "degraded", ["undervoltage_seen", "overheated_seen"]
    )


def test_sensor_timing_reasons_follow_the_timing_guards_own_rule() -> None:
    """Every state the guard calls degraded is reported, and no other."""
    reported = {
        state
        for state in ("unknown", "ok", "timestamp_lag", "rate_mismatch")
        if _evaluate(sensor_timing_states={state}).degradation_reasons == [f"sensor_{state}"]
    }

    assert reported == {
        state
        for state in ("unknown", "ok", "timestamp_lag", "rate_mismatch")
        if SensorTimingGuard(state=state).degraded
    }
    assert _evaluate(
        sensor_timing_states={"rate_mismatch", "timestamp_lag", "ok"}
    ).degradation_reasons == ["sensor_timestamp_lag", "sensor_rate_mismatch"]


def test_processing_and_storage_failures() -> None:
    verdict = _evaluate(
        loop_state=ProcessingLoopState(
            processing_state=ProcessingHealth.FATAL,
            processing_failure_count=2,
            last_failure_category="io_error",
        ),
        persistence=_persistence(write_error="disk full", analyzing_run_count=1),
        raw_capture=RawCaptureRuntimeSnapshot(
            dropped_chunks=1, write_error_chunks=1, pressure_state="warn"
        ),
    )

    assert verdict.status == "degraded"
    assert verdict.degradation_reasons == [
        f"processing_state:{ProcessingHealth.FATAL}",
        "processing_failures",
        "processing_failure:io_error",
        "persistence_write_error",
        "analyzing_runs_present",
        "raw_capture_dropped_chunks",
        "raw_capture_write_errors",
        "raw_capture_pressure:warn",
    ]
    assert verdict.subsystems["processing"] == SubsystemHealth(
        "unhealthy",
        ["processing_state_not_ok", "processing_failures", "processing_failure_category"],
    )
    assert verdict.subsystems["recorder"] == SubsystemHealth(
        "unhealthy", ["persistence_write_error"]
    )
    assert verdict.subsystems["post_analysis"] == SubsystemHealth(
        "degraded", ["analyzing_runs_present"]
    )
    assert verdict.subsystems["raw_capture"] == SubsystemHealth(
        "unhealthy",
        ["raw_capture_write_errors", "raw_capture_dropped_chunks", "raw_capture_pressure"],
    )


def test_recent_data_loss_reasons_name_each_counter_above_zero() -> None:
    assert recent_data_loss_reasons(_NO_RECENT_LOSS) == []
    assert recent_data_loss_reasons(
        {**_NO_RECENT_LOSS, "frame_loss_sensors": 1, "parse_errors": 3}
    ) == ["frames_dropped", "parse_errors"]

    verdict = _evaluate(recent_loss={**_NO_RECENT_LOSS, "server_queue_drops": 2})

    assert verdict.status == "warn"
    assert verdict.degradation_reasons == ["server_queue_drops"]
    assert verdict.subsystems["ingest"] == SubsystemHealth("degraded", ["server_queue_drops"])
