"""The system health verdict: overall status, its reasons, and per-subsystem health.

``evaluate_health`` decides; ``web/health_snapshot.py`` only serialises the
result next to the raw counters. The updater's boot check does not read the
overall ``status`` (``updates/boot_check.py::not_working_reason`` judges single
fields), but boot checks of earlier releases revert an update whose status is
``warn``. Conditions that going back to the previous version cannot fix
therefore degrade only their own subsystem and stay out of ``status`` and
``degradation_reasons``:

- an outdated sensor firmware (``firmware``): a sensor still to be flashed,
- an outdated root side (``root_side``): every device runs the root side of an
  older release until an operator reinstalls it,
- undervoltage or overheating seen this boot (``power``): the supply is not the
  server's fault,
- a history database that was set aside (``database``,
  ``history_db_quarantined``): the previous version could not open it either,
  or would set aside the one this version created.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Literal

from vibesensor.health.state import RuntimeHealthState
from vibesensor.ingest.diagnostics import RawCaptureRuntimeSnapshot
from vibesensor.ingest.sensor_timing import DEGRADED_TIMING_STATES, SensorTimingState
from vibesensor.live.processing_loop import ProcessingHealth, ProcessingLoopState
from vibesensor.power.monitor import PowerSnapshot
from vibesensor.recording.status_reporting import RunRecorderHealthSnapshot

__all__ = [
    "HealthVerdict",
    "SubsystemHealth",
    "evaluate_health",
    "recent_data_loss_reasons",
]

_RECENT_DROP_COUNTERS = (
    "buffer_overflow_drops",
    "queue_overflow_drops",
    "server_queue_drops",
    "parse_errors",
)


@dataclass(frozen=True, slots=True)
class SubsystemHealth:
    status: Literal["ready", "degraded", "unhealthy"] = "ready"
    reason_codes: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class HealthVerdict:
    status: Literal["ok", "warn", "degraded"]
    """``degraded`` when something is broken, ``warn`` when something only needs attention."""
    degradation_reasons: list[str]
    subsystems: dict[str, SubsystemHealth]


def recent_data_loss_reasons(recent_loss: Mapping[str, int]) -> list[str]:
    """Data-loss reasons from the recent window only.

    The cumulative totals never reset, so warning on them kept health at
    "warn" forever after a single dropped frame. *recent_loss* holds
    ``frame_loss_clients`` and the four recent drop counters.
    """
    reasons = ["frames_dropped"] if recent_loss["frame_loss_clients"] > 0 else []
    reasons += [key for key in _RECENT_DROP_COUNTERS if recent_loss[key] > 0]
    return reasons


def _subsystem(
    *,
    unhealthy: list[str] | None = None,
    degraded: list[str] | None = None,
) -> SubsystemHealth:
    unhealthy_reasons = unhealthy or []
    degraded_reasons = degraded or []
    if unhealthy_reasons:
        return SubsystemHealth("unhealthy", [*unhealthy_reasons, *degraded_reasons])
    if degraded_reasons:
        return SubsystemHealth("degraded", degraded_reasons)
    return SubsystemHealth()


def _active(*conditions: tuple[str, bool]) -> list[str]:
    return [reason for reason, active in conditions if active]


def evaluate_health(
    *,
    health_state: RuntimeHealthState,
    loop_state: ProcessingLoopState,
    recent_loss: Mapping[str, int],
    persistence: RunRecorderHealthSnapshot,
    sensor_timing_states: Collection[SensorTimingState],
    raw_capture: RawCaptureRuntimeSnapshot,
    root_side_outdated: bool,
    sensor_firmware_outdated: bool,
    power: PowerSnapshot,
) -> HealthVerdict:
    """Judge the system from its runtime state (see the module docstring for what stays out).

    *sensor_timing_states* are the timing states of the active sensors.
    """
    processing_ok = loop_state.processing_state == ProcessingHealth.OK
    data_loss_reasons = recent_data_loss_reasons(recent_loss)
    # (reason, active, is an error). Order is part of the API: tools read the list.
    conditions: list[tuple[str, bool, bool]] = [
        (
            f"startup_state:{health_state.startup_state}",
            health_state.startup_state != "ready",
            True,
        ),
        ("startup_error", bool(health_state.startup_error), True),
        ("background_task_failures", bool(health_state.background_task_failures), True),
        ("startup_warnings", bool(health_state.startup_warnings), False),
        ("db_corruption_detected", health_state.db_corruption_detected, True),
        (f"processing_state:{loop_state.processing_state}", not processing_ok, True),
        ("processing_failures", loop_state.processing_failure_count > 0, False),
        (
            f"processing_failure:{loop_state.last_failure_category}",
            bool(loop_state.last_failure_category),
            False,
        ),
        ("sample_rate_mismatch", bool(loop_state.sample_rate_mismatch_logged), False),
        ("frame_size_mismatch", bool(loop_state.frame_size_mismatch_logged), False),
        *((reason, True, False) for reason in data_loss_reasons),
        ("persistence_write_error", bool(persistence["write_error"]), True),
        ("persistence_samples_dropped", persistence["samples_dropped"] > 0, False),
        ("analyzing_runs_present", persistence["analyzing_run_count"] > 0, False),
        ("last_analysis_failed", bool(persistence["last_completed_run_error"]), False),
        # A sensor whose stamps fall behind real time, or that delivers samples at
        # another rate than it declares, records data analysis cannot use.
        *(
            (f"sensor_{state}", state in sensor_timing_states, False)
            for state in DEGRADED_TIMING_STATES
        ),
        ("raw_capture_dropped_chunks", raw_capture.dropped_chunks > 0, False),
        ("raw_capture_write_errors", raw_capture.write_error_chunks > 0, True),
        (
            f"raw_capture_pressure:{raw_capture.pressure_state}",
            raw_capture.pressure_state != "ok",
            False,
        ),
    ]
    degradation_reasons = [reason for reason, active, _is_error in conditions if active]
    has_error = any(active and is_error for _reason, active, is_error in conditions)
    status: Literal["ok", "warn", "degraded"] = "ok"
    if degradation_reasons:
        status = "degraded" if has_error else "warn"

    subsystems = {
        "runtime": _subsystem(
            unhealthy=_active(
                ("startup_not_ready", health_state.startup_state != "ready"),
                ("startup_error", bool(health_state.startup_error)),
                ("background_task_failures", bool(health_state.background_task_failures)),
            ),
            degraded=_active(("startup_warnings", bool(health_state.startup_warnings))),
        ),
        "database": _subsystem(
            unhealthy=_active(("db_corruption_detected", health_state.db_corruption_detected)),
            degraded=_active(
                ("history_db_quarantined", bool(health_state.history_db_quarantined)),
            ),
        ),
        "processing": _subsystem(
            unhealthy=_active(("processing_state_not_ok", not processing_ok)),
            degraded=_active(
                ("processing_failures", loop_state.processing_failure_count > 0),
                ("processing_failure_category", bool(loop_state.last_failure_category)),
                ("sample_rate_mismatch", bool(loop_state.sample_rate_mismatch_logged)),
                ("frame_size_mismatch", bool(loop_state.frame_size_mismatch_logged)),
            ),
        ),
        "ingest": _subsystem(degraded=data_loss_reasons),
        "raw_capture": _subsystem(
            unhealthy=_active(("raw_capture_write_errors", raw_capture.write_error_chunks > 0)),
            degraded=_active(
                ("raw_capture_dropped_chunks", raw_capture.dropped_chunks > 0),
                ("raw_capture_pressure", raw_capture.pressure_state != "ok"),
            ),
        ),
        "recorder": _subsystem(
            unhealthy=_active(("persistence_write_error", bool(persistence["write_error"]))),
            degraded=_active(
                ("persistence_samples_dropped", persistence["samples_dropped"] > 0),
            ),
        ),
        "post_analysis": _subsystem(
            unhealthy=_active(
                ("last_analysis_failed", bool(persistence["last_completed_run_error"])),
            ),
            degraded=_active(
                ("analyzing_runs_present", persistence["analyzing_run_count"] > 0),
            ),
        ),
        "websocket": _subsystem(),
        "updates": _subsystem(),
        "firmware": _subsystem(
            degraded=_active(("sensor_firmware_outdated", sensor_firmware_outdated)),
        ),
        "hotspot_network": _subsystem(),
        "root_side": _subsystem(degraded=_active(("root_side_outdated", root_side_outdated))),
        "power": _subsystem(
            degraded=_active(
                ("undervoltage_seen", power["undervoltage_seen"]),
                ("overheated_seen", power["hottest_state_seen"] == "hot"),
            ),
        ),
    }
    return HealthVerdict(
        status=status,
        degradation_reasons=degradation_reasons,
        subsystems=subsystems,
    )
