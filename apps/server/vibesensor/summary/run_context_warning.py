"""Shared warning contracts and normalization helpers for run-context concerns."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

from vibesensor.common.json_types import JsonValue, is_json_object
from vibesensor.common.json_utils import i18n_ref
from vibesensor.settings.order_reference_settings import (
    order_reference_mapping_from_spec,
    order_reference_spec_from_mapping,
)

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
WarningSeverity = Literal["warn", "error"]


@dataclass(frozen=True, slots=True)
class RunContextWarning:
    """App-level warning model shared by diagnostics and history workflows."""

    code: str
    severity: WarningSeverity
    applies_to: str
    title: JsonValue
    detail: JsonValue | None = None


type RunContextWarningsInput = Sequence[RunContextWarning | JsonValue] | None


def build_summary_warnings(
    metadata: Mapping[str, object],
    *,
    reference_complete: bool,
) -> list[RunContextWarning]:
    """Build language-neutral trust warnings stored with the analysis summary."""
    warnings: list[RunContextWarning] = []
    if not reference_complete or bool(metadata.get("incomplete_for_order_analysis")):
        warnings.append(
            RunContextWarning(
                code=WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
                severity="warn",
                applies_to="order_analysis",
                title=i18n_ref("RUN_CONTEXT_WARNING_REFERENCE_INCOMPLETE_TITLE"),
                detail=i18n_ref("RUN_CONTEXT_WARNING_REFERENCE_INCOMPLETE_DETAIL"),
            )
        )
    # The Pi's supply dipped or it overheated while recording (power/monitor.py).
    power_issues = metadata.get("power_issues")
    for issue, code in (
        ("undervoltage", WARNING_CODE_POWER_UNDERVOLTAGE),
        ("overheated", WARNING_CODE_POWER_OVERHEATED),
    ):
        if isinstance(power_issues, list) and issue in power_issues:
            key = f"RUN_CONTEXT_WARNING_POWER_{issue.upper()}"
            warnings.append(
                RunContextWarning(
                    code=code,
                    severity="warn",
                    applies_to="run",
                    title=i18n_ref(f"{key}_TITLE"),
                    detail=i18n_ref(f"{key}_DETAIL"),
                )
            )
    return warnings


def normalize_run_context_warnings(
    warnings: RunContextWarningsInput,
) -> list[RunContextWarning]:
    """Return normalized warning models from stored domain objects or JSON-shaped payloads."""
    if warnings is None:
        return []
    normalized: list[RunContextWarning] = []
    for warning in warnings:
        if isinstance(warning, RunContextWarning):
            normalized.append(warning)
            continue
        if not is_json_object(warning):
            continue
        normalized.append(
            RunContextWarning(
                code=str(warning.get("code") or ""),
                severity=cast(WarningSeverity, str(warning.get("severity") or "warn")),
                applies_to=str(warning.get("applies_to") or "order_analysis"),
                title=warning.get("title"),
                detail=warning.get("detail"),
            )
        )
    return normalized


def add_current_context_warnings(
    warnings: RunContextWarningsInput,
    *,
    metadata: RunMetadata | None,
    current_active_car_snapshot: CarSnapshot | None,
) -> list[RunContextWarning]:
    """Return warning models enriched with any current-context warning."""
    normalized = normalize_run_context_warnings(warnings)
    dynamic_warning = _build_car_settings_changed_warning(
        metadata,
        current_active_car_snapshot=current_active_car_snapshot,
    )
    if dynamic_warning is not None and dynamic_warning.code not in {
        warning.code for warning in normalized
    }:
        normalized.append(dynamic_warning)
    return normalized


def _build_car_settings_changed_warning(
    metadata: RunMetadata | None,
    *,
    current_active_car_snapshot: CarSnapshot | None,
) -> RunContextWarning | None:
    if current_active_car_snapshot is None or metadata is None:
        return None
    recorded_car = metadata.car
    recorded_settings = _normalized_recorded_order_reference(metadata)
    if recorded_car is None:
        return None
    if recorded_settings == _normalized_current_car_settings(current_active_car_snapshot):
        return None
    return RunContextWarning(
        code=WARNING_CODE_CAR_SETTINGS_CHANGED,
        severity="warn",
        applies_to="order_analysis",
        title={"_i18n_key": "RUN_CONTEXT_WARNING_CAR_SETTINGS_CHANGED_TITLE"},
        detail={
            "_i18n_key": "RUN_CONTEXT_WARNING_CAR_SETTINGS_CHANGED_DETAIL",
            "run_car": _car_label(recorded_car.name, recorded_car.car_type),
            "current_car": _car_label(
                current_active_car_snapshot.name,
                current_active_car_snapshot.car_type,
            ),
        },
    )


def _normalized_recorded_order_reference(
    metadata: RunMetadata,
) -> tuple[tuple[str, float | str], ...]:
    spec = metadata.order_reference_spec
    if spec is None:
        return ()
    return tuple(sorted(order_reference_mapping_from_spec(spec).items()))


def _normalized_current_car_settings(
    snapshot: CarSnapshot,
) -> tuple[tuple[str, float | str], ...]:
    spec = order_reference_spec_from_mapping(snapshot.aspects)
    if spec is None:
        return ()
    return tuple(sorted(order_reference_mapping_from_spec(spec).items()))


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
