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

_SUBSYSTEMS = (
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
)
"""The subsystems ``/api/health`` lists, in its order; some have no condition yet."""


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
    ``frame_loss_sensors`` and the four recent drop counters.
    """
    reasons = ["frames_dropped"] if recent_loss["frame_loss_sensors"] > 0 else []
    reasons += [key for key in _RECENT_DROP_COUNTERS if recent_loss[key] > 0]
    return reasons


@dataclass(frozen=True, slots=True)
class _Condition:
    """One thing that may be wrong, and where it shows."""

    active: bool
    reason: str
    status: Literal["warn", "degraded"] | None = None
    """What it makes the overall status; ``None`` for what stays out of it."""
    subsystem: str | None = None
    health: Literal["degraded", "unhealthy"] = "degraded"
    code: str | None = None
    """The subsystem's reason code where it is not *reason*."""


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
    # The order is part of the API: tools read the reasons as lists.
    conditions = [
        _Condition(
            health_state.startup_state != "ready",
            f"startup_state:{health_state.startup_state}",
            "degraded",
            "runtime",
            "unhealthy",
            code="startup_not_ready",
        ),
        _Condition(
            bool(health_state.startup_error), "startup_error", "degraded", "runtime", "unhealthy"
        ),
        _Condition(
            bool(health_state.background_task_failures),
            "background_task_failures",
            "degraded",
            "runtime",
            "unhealthy",
        ),
        _Condition(bool(health_state.startup_warnings), "startup_warnings", "warn", "runtime"),
        _Condition(
            health_state.db_corruption_detected,
            "db_corruption_detected",
            "degraded",
            "database",
            "unhealthy",
        ),
        _Condition(
            bool(health_state.history_db_quarantined),
            "history_db_quarantined",
            subsystem="database",
        ),
        _Condition(
            not processing_ok,
            f"processing_state:{loop_state.processing_state}",
            "degraded",
            "processing",
            "unhealthy",
            code="processing_state_not_ok",
        ),
        _Condition(
            loop_state.processing_failure_count > 0, "processing_failures", "warn", "processing"
        ),
        _Condition(
            bool(loop_state.last_failure_category),
            f"processing_failure:{loop_state.last_failure_category}",
            "warn",
            "processing",
            code="processing_failure_category",
        ),
        _Condition(
            bool(loop_state.sample_rate_mismatch_logged),
            "sample_rate_mismatch",
            "warn",
            "processing",
        ),
        _Condition(
            bool(loop_state.frame_size_mismatch_logged),
            "frame_size_mismatch",
            "warn",
            "processing",
        ),
        *(
            _Condition(True, reason, "warn", "ingest")
            for reason in recent_data_loss_reasons(recent_loss)
        ),
        _Condition(
            bool(persistence["write_error"]),
            "persistence_write_error",
            "degraded",
            "recorder",
            "unhealthy",
        ),
        _Condition(
            persistence["samples_dropped"] > 0, "persistence_samples_dropped", "warn", "recorder"
        ),
        _Condition(
            persistence["analyzing_run_count"] > 0,
            "analyzing_runs_present",
            "warn",
            "post_analysis",
        ),
        _Condition(
            bool(persistence["last_completed_run_error"]),
            "last_analysis_failed",
            "warn",
            "post_analysis",
            "unhealthy",
        ),
        # A sensor whose stamps fall behind real time, or that delivers samples at
        # another rate than it declares, records data analysis cannot use.
        *(
            _Condition(state in sensor_timing_states, f"sensor_{state}", "warn")
            for state in DEGRADED_TIMING_STATES
        ),
        _Condition(
            raw_capture.dropped_chunks > 0, "raw_capture_dropped_chunks", "warn", "raw_capture"
        ),
        _Condition(
            raw_capture.write_error_chunks > 0,
            "raw_capture_write_errors",
            "degraded",
            "raw_capture",
            "unhealthy",
        ),
        _Condition(
            raw_capture.pressure_state != "ok",
            f"raw_capture_pressure:{raw_capture.pressure_state}",
            "warn",
            "raw_capture",
            code="raw_capture_pressure",
        ),
        _Condition(sensor_firmware_outdated, "sensor_firmware_outdated", subsystem="firmware"),
        _Condition(root_side_outdated, "root_side_outdated", subsystem="root_side"),
        _Condition(power["undervoltage_seen"], "undervoltage_seen", subsystem="power"),
        _Condition(power["hottest_state_seen"] == "hot", "overheated_seen", subsystem="power"),
    ]
    active = [condition for condition in conditions if condition.active]
    statuses = {condition.status for condition in active}
    return HealthVerdict(
        status="degraded" if "degraded" in statuses else "warn" if "warn" in statuses else "ok",
        degradation_reasons=[c.reason for c in active if c.status is not None],
        subsystems={
            name: _subsystem_health([c for c in active if c.subsystem == name])
            for name in _SUBSYSTEMS
        },
    )


def _subsystem_health(active: list[_Condition]) -> SubsystemHealth:
    """The worst of a subsystem's *active* conditions, that kind's reason codes first."""
    if not active:
        return SubsystemHealth()
    unhealthy = [c.code or c.reason for c in active if c.health == "unhealthy"]
    degraded = [c.code or c.reason for c in active if c.health == "degraded"]
    return SubsystemHealth("unhealthy" if unhealthy else "degraded", unhealthy + degraded)
