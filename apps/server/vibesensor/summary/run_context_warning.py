"""Run warnings: language-neutral ``warnings`` rows of the stored analysis."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal

from vibesensor.common.json_types import JsonSchemaNestedValue
from vibesensor.common.json_utils import i18n_ref
from vibesensor.domain.order_reference import (
    order_reference_mapping_from_spec,
    order_reference_spec_from_mapping,
)
from vibesensor.summary.contracts import SummaryWarningResponse

if TYPE_CHECKING:
    from vibesensor.domain.car import CarSnapshot
    from vibesensor.recording.run_schema import RunMetadata

WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE = "reference_context_incomplete"
WARNING_CODE_CAR_SETTINGS_CHANGED = "car_settings_changed"
WARNING_CODE_VEHICLE_CONTEXT_ALIGNMENT_INCOMPLETE = "vehicle_context_alignment_incomplete"
WARNING_CODE_SPEED_MISSING = "speed_missing"
WARNING_CODE_RAW_REPLAY_COVERAGE_INCOMPLETE = "raw_replay_coverage_incomplete"
WARNING_CODE_RAW_REPLAY_LEGACY_FALLBACK = "raw_replay_legacy_fallback"
WARNING_CODE_RAW_REPLAY_DROPPED_CHUNKS = "raw_replay_dropped_chunks"
WARNING_CODE_RAW_REPLAY_TIMING_FALLBACK = "raw_replay_timing_fallback"
WARNING_CODE_RAW_REPLAY_FFT_UNUSABLE = "raw_replay_fft_unusable"
WARNING_CODE_RAW_REPLAY_SYNC_UNVERIFIED = "raw_replay_sync_unverified"
WARNING_CODE_RAW_CAPTURE_LOSS_POLICY = "raw_capture_loss_policy"
WARNING_CODE_RAW_CAPTURE_FINALIZE_DEGRADED = "raw_capture_finalize_degraded"
WARNING_CODE_POWER_UNDERVOLTAGE = "power_undervoltage"
WARNING_CODE_POWER_OVERHEATED = "power_overheated"
WARNING_CODE_RECORDING_INTERRUPTED = "recording_interrupted"
WARNING_CODE_SENSOR_LOOSE_MOUNT = "sensor_loose_mount"


def run_context_warning(
    code: str,
    text_key: str,
    *,
    applies_to: str,
    severity: Literal["warn", "error"] = "warn",
    title: Mapping[str, JsonSchemaNestedValue] | None = None,
    detail: Mapping[str, JsonSchemaNestedValue] | None = None,
) -> SummaryWarningResponse:
    """A warning worded by ``RUN_CONTEXT_WARNING_<text_key>_TITLE`` and ``_DETAIL``.

    *title* and *detail* are the values those texts are filled in with.
    """
    key = f"RUN_CONTEXT_WARNING_{text_key}"
    return {
        "code": code,
        "severity": severity,
        "applies_to": applies_to,
        "title": {**i18n_ref(f"{key}_TITLE"), **(title or {})},
        "detail": {**i18n_ref(f"{key}_DETAIL"), **(detail or {})},
    }


def build_summary_warnings(metadata: RunMetadata) -> list[SummaryWarningResponse]:
    """What *metadata* itself warns of: an incomplete car reference, or the Pi's power."""
    warnings: list[SummaryWarningResponse] = []
    if not metadata.reference_complete or metadata.incomplete_for_order_analysis:
        warnings.append(
            run_context_warning(
                WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
                "REFERENCE_INCOMPLETE",
                applies_to="order_analysis",
            )
        )
    # The Pi's supply dipped or it overheated while recording (power/monitor.py).
    for issue, code in (
        ("undervoltage", WARNING_CODE_POWER_UNDERVOLTAGE),
        ("overheated", WARNING_CODE_POWER_OVERHEATED),
    ):
        if issue in metadata.power_issues:
            warnings.append(run_context_warning(code, f"POWER_{issue.upper()}", applies_to="run"))
    return warnings


def car_settings_changed_warning(
    metadata: RunMetadata, active_car: CarSnapshot | None
) -> SummaryWarningResponse | None:
    """Warn when *active_car* does not have the settings the run was recorded with."""
    recorded_car = metadata.car
    if active_car is None or recorded_car is None:
        return None
    recorded = metadata.order_reference_spec
    current = order_reference_spec_from_mapping(active_car.aspects)
    if (recorded and order_reference_mapping_from_spec(recorded)) == (
        current and order_reference_mapping_from_spec(current)
    ):
        return None
    return run_context_warning(
        WARNING_CODE_CAR_SETTINGS_CHANGED,
        "CAR_SETTINGS_CHANGED",
        applies_to="order_analysis",
        detail={
            "run_car": _car_label(recorded_car.name, recorded_car.car_type),
            "current_car": _car_label(active_car.name, active_car.car_type),
        },
    )


def _car_label(name_value: str | None, car_type_value: str | None) -> str:
    name = str(name_value or "").strip()
    car_type = str(car_type_value or "").strip()
    if name and car_type:
        return f"{name} ({car_type})"
    if name:
        return name
    if car_type:
        return car_type
    return "captured vehicle profile"
