"""Render every code the health verdict can send, from the server code that decides it.

``/api/health`` lists ``degradation_reasons``, per-subsystem ``reason_codes``
and a ``processing_state``, all plain strings in the HTTP contract. The UI
translates each one, so ``apps/ui/src/generated/health_codes.ts`` (written by
``make sync-contracts``) lists them: a UI test then fails for a code that has
no catalog text in English or Dutch.

The lists come from running ``vibesensor.health.verdict.evaluate_health`` with
every condition active, once for each value of the inputs a code names
(startup state, processing state, failure category, raw-capture pressure,
sensor timing state, temperature). ``_require_all_set`` fails the generator
when an input gains a field this module does not set, so a new condition
cannot stay inactive here unnoticed.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from typing import get_args, get_type_hints

from vibesensor.health.state import RuntimeHealthState
from vibesensor.health.verdict import evaluate_health
from vibesensor.ingest.diagnostics import (
    RawCapturePressureState,
    RawCaptureRuntimeSnapshot,
)
from vibesensor.ingest.sensor_timing import SensorTimingState
from vibesensor.live.processing_loop import (
    ProcessingFailureCategory,
    ProcessingHealth,
    ProcessingLoopState,
)
from vibesensor.power.monitor import PowerSnapshot, TemperatureState
from vibesensor.recording.status_reporting import RunRecorderHealthSnapshot

_HEADER = (
    "// Generated from vibesensor.health.verdict (tools/config/generate_health_codes.py)\n"
    "// Do not edit manually; run make sync-contracts\n\n"
)

# Fields that only describe a state and that no health condition reads.
_DESCRIPTIVE_FIELDS = {
    "RuntimeHealthState": {"startup_phase", "db_corruption_details"},
    "ProcessingLoopState": {
        "processing_failure_categories",
        "last_failure_message",
        "last_tick_duration_s",
        "max_tick_duration_s",
        "tick_count",
    },
    "RawCaptureRuntimeSnapshot": {"queue_depth", "queue_max_depth"},
    "RunRecorderHealthSnapshot": {
        "analysis_in_progress",
        "analysis_queue_depth",
        "analysis_queue_max_depth",
        "analysis_active_run_id",
        "analysis_started_at",
        "analysis_elapsed_s",
        "analysis_queue_oldest_age_s",
        "analyzing_oldest_age_s",
        "samples_written",
        "last_completed_run_id",
    },
    "PowerSnapshot": {"undervoltage_now", "temperature_c", "temperature_state"},
}


def _require_all_set(
    name: str, values: Mapping[str, object], every_field: set[str]
) -> None:
    """Fail when a field the verdict may read is unset (falsy) or unknown here."""
    descriptive = _DESCRIPTIVE_FIELDS[name]
    unset = sorted(
        field for field in every_field - descriptive if not values.get(field)
    )
    if unset:
        msg = (
            f"{name} has fields {unset} that generate_health_codes.py does not set: "
            "set them to a value that trips their condition, or list them as descriptive"
        )
        raise ValueError(msg)


def _health_state(startup_state: str) -> RuntimeHealthState:
    state = RuntimeHealthState()
    if startup_state == "failed":
        state.mark_failed("bootstrap", "error")
    elif startup_state == "ready":
        state.mark_ready()
    state.startup_error = "error"
    state.background_task_failures = {"task": "error"}
    state.startup_warnings = ["warning"]
    state.db_corruption_detected = True
    state.history_db_quarantined = ["entry"]
    _require_all_set(
        "RuntimeHealthState",
        {field.name: getattr(state, field.name) for field in dataclasses.fields(state)},
        {field.name for field in dataclasses.fields(state)},
    )
    return state


def _startup_states() -> list[str]:
    """The startup states ``RuntimeHealthState`` moves through."""
    failed = RuntimeHealthState()
    failed.mark_failed("bootstrap", "error")
    ready = RuntimeHealthState()
    ready.mark_ready()
    return sorted(
        {RuntimeHealthState().startup_state, failed.startup_state, ready.startup_state}
    )


def _loop_state(
    processing: ProcessingHealth, category: ProcessingFailureCategory
) -> ProcessingLoopState:
    state = ProcessingLoopState(
        processing_state=processing,
        processing_failure_count=1,
        last_failure_category=category.value,
        sample_rate_mismatch_logged={"sensor"},
        frame_size_mismatch_logged={"sensor"},
    )
    _require_all_set(
        "ProcessingLoopState",
        {field.name: getattr(state, field.name) for field in dataclasses.fields(state)},
        {field.name for field in dataclasses.fields(state)},
    )
    return state


def _raw_capture(pressure: RawCapturePressureState) -> RawCaptureRuntimeSnapshot:
    snapshot = RawCaptureRuntimeSnapshot(
        dropped_chunks=1, write_error_chunks=1, pressure_state=pressure
    )
    values = {
        field.name: getattr(snapshot, field.name)
        for field in dataclasses.fields(snapshot)
    }
    _require_all_set(
        "RawCaptureRuntimeSnapshot",
        values,
        {field.name for field in dataclasses.fields(snapshot)},
    )
    return snapshot


def _persistence() -> RunRecorderHealthSnapshot:
    snapshot: RunRecorderHealthSnapshot = {
        "write_error": "error",
        "analysis_in_progress": True,
        "analysis_queue_depth": 1,
        "analysis_queue_max_depth": 1,
        "analysis_active_run_id": None,
        "analysis_started_at": None,
        "analysis_elapsed_s": None,
        "analysis_queue_oldest_age_s": None,
        "analyzing_run_count": 1,
        "analyzing_oldest_age_s": None,
        "samples_written": 0,
        "samples_dropped": 1,
        "last_completed_run_id": None,
        "last_completed_run_error": "error",
    }
    _require_all_set(
        "RunRecorderHealthSnapshot",
        snapshot,
        set(get_type_hints(RunRecorderHealthSnapshot)),
    )
    return snapshot


def _power(hottest: TemperatureState) -> PowerSnapshot:
    snapshot: PowerSnapshot = {
        "undervoltage_now": None,
        "undervoltage_seen": True,
        "temperature_c": None,
        "temperature_state": "unknown",
        "hottest_state_seen": hottest,
    }
    _require_all_set("PowerSnapshot", snapshot, set(get_type_hints(PowerSnapshot)))
    return snapshot


def _literal_values(alias: object) -> tuple[str, ...]:
    """The members of a ``Literal`` or a ``type X = Literal[...]`` alias."""
    return get_args(getattr(alias, "__value__", alias))


def health_codes() -> dict[str, list[str]]:
    """Every degradation reason, subsystem, subsystem reason code and processing state."""
    reasons: set[str] = set()
    subsystems: set[str] = set()
    subsystem_reasons: set[str] = set()
    recent_loss = {
        "frame_loss_sensors": 1,
        "buffer_overflow_drops": 1,
        "queue_overflow_drops": 1,
        "server_queue_drops": 1,
        "parse_errors": 1,
    }
    timing_states: tuple[SensorTimingState, ...] = _literal_values(SensorTimingState)  # type: ignore[assignment]
    for startup in _startup_states():
        for processing in ProcessingHealth:
            for category in ProcessingFailureCategory:
                for pressure in _literal_values(RawCapturePressureState):
                    for hottest in _literal_values(TemperatureState):
                        verdict = evaluate_health(
                            health_state=_health_state(startup),
                            loop_state=_loop_state(processing, category),
                            recent_loss=recent_loss,
                            persistence=_persistence(),
                            sensor_timing_states=timing_states,
                            raw_capture=_raw_capture(pressure),  # type: ignore[arg-type]
                            root_side_outdated=True,
                            sensor_firmware_outdated=True,
                            power=_power(hottest),  # type: ignore[arg-type]
                        )
                        reasons.update(verdict.degradation_reasons)
                        for name, subsystem in verdict.subsystems.items():
                            subsystems.add(name)
                            subsystem_reasons.update(subsystem.reason_codes)
    return {
        "healthDegradationReasons": sorted(reasons),
        "healthSubsystemNames": sorted(subsystems),
        "healthSubsystemReasonCodes": sorted(subsystem_reasons),
        "healthProcessingStates": sorted(state.value for state in ProcessingHealth),
    }


_DOCS = {
    "healthDegradationReasons": "Every entry `/api/health` can list in `degradation_reasons`.",
    "healthSubsystemNames": "Every key of `/api/health` `subsystems`.",
    "healthSubsystemReasonCodes": "Every entry a subsystem can list in `reason_codes`.",
    "healthProcessingStates": "Every `/api/health` `processing_state`.",
}


def render_health_codes_module() -> str:
    parts = [_HEADER.rstrip("\n") + "\n"]
    for name, values in health_codes().items():
        parts.append(
            f"\n/** {_DOCS[name]} */\n"
            f"export const {name} = {json.dumps(values, indent=2)} as const;\n"
        )
    return "".join(parts)
