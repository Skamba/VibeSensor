"""Boundary translators for persisted run metadata payloads."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import cast

import msgspec

from vibesensor.common.json_types import JsonObject, is_json_object
from vibesensor.common.json_utils import as_float_or_none, as_int_or_none
from vibesensor.common.scalars import text_or_none
from vibesensor.common.time_utils import coerce_utc_offset_seconds
from vibesensor.domain.diagnostic_case import Symptom
from vibesensor.domain.engine_profile import engine_profile_payload
from vibesensor.power.monitor import POWER_ISSUES, PowerIssue
from vibesensor.recording.run_schema import (
    GUIDED_PHASES,
    PEAK_PICKER_METHOD,
    RUN_METADATA_TYPE,
    RUN_SCHEMA_VERSION,
    RawCaptureFinalizeStatus,
    RunCarMetadata,
    RunFinalizationStageResult,
    RunFinalizationStageStatus,
    RunGuidedPhase,
    RunMetadata,
    RunRawCaptureFinalize,
    RunSensorMetadata,
    RunStartClock,
)
from vibesensor.settings.analysis_settings_codec import (
    analysis_settings_snapshot_from_mapping,
    analysis_settings_snapshot_to_metadata,
)
from vibesensor.settings.car_config import (
    car_order_reference_status_from_mapping,
    car_order_reference_status_payload_from_domain,
    drive_layout_or_none,
    engine_profile_or_none,
    final_drive_axle_or_none,
    fuel_type_or_none,
)

_LOGGER = logging.getLogger(__name__)

_RAW_CAPTURE_FINALIZE_STATUSES: frozenset[str] = frozenset(
    {"completed", "not_configured", "enqueue_timeout", "timeout", "failed"}
)
_FINALIZATION_STAGE_STATUSES: frozenset[str] = frozenset({"ok", "skipped", "degraded", "failed"})


def _text(data: Mapping[str, object], key: str) -> str:
    """The stripped text at *key*, or ``""`` when it is missing or not text."""
    return text_or_none(data.get(key)) or ""


def run_metadata_from_json(data: str | bytes | bytearray) -> RunMetadata:
    """Decode persisted metadata JSON text into the canonical typed object."""

    payload = msgspec.json.decode(data)
    if not is_json_object(payload):
        raise TypeError("run metadata JSON must decode to an object")
    return run_metadata_from_mapping(payload)


def run_metadata_from_mapping(data: Mapping[str, object]) -> RunMetadata:
    """Normalize a raw persisted metadata mapping into the canonical typed object."""

    run_id = _text(data, "run_id")
    if not run_id:
        _LOGGER.warning("run_metadata_from_mapping: missing or empty run_id in record %r", data)
    language = text_or_none(data.get("language"))
    return RunMetadata(
        record_type=_text(data, "record_type") or RUN_METADATA_TYPE,
        schema_version=_text(data, "schema_version") or RUN_SCHEMA_VERSION,
        run_id=run_id,
        start_time_utc=_text(data, "start_time_utc"),
        end_time_utc=text_or_none(data.get("end_time_utc")),
        sensor_model=_text(data, "sensor_model") or "unknown",
        firmware_version=text_or_none(data.get("firmware_version")),
        strength_algorithm_version=text_or_none(data.get("strength_algorithm_version")),
        peak_detector_version=text_or_none(data.get("peak_detector_version")),
        calibration_profile_id=text_or_none(data.get("calibration_profile_id")),
        vehicle_baseline_profile_id=text_or_none(data.get("vehicle_baseline_profile_id")),
        raw_sample_rate_hz=as_int_or_none(data.get("raw_sample_rate_hz")),
        configured_raw_sample_rate_hz=as_int_or_none(data.get("configured_raw_sample_rate_hz")),
        feature_interval_s=as_float_or_none(data.get("feature_interval_s")),
        fft_window_size_samples=as_int_or_none(data.get("fft_window_size_samples")),
        fft_window_type=text_or_none(data.get("fft_window_type")),
        peak_picker_method=_text(data, "peak_picker_method") or PEAK_PICKER_METHOD,
        accel_scale_g_per_lsb=as_float_or_none(data.get("accel_scale_g_per_lsb")),
        incomplete_for_order_analysis=bool(data.get("incomplete_for_order_analysis", False)),
        analysis_settings=analysis_settings_snapshot_from_mapping(
            data.get("analysis_settings_snapshot"),
        ),
        car=run_car_metadata_from_mapping(data.get("active_car_snapshot")),
        sensor_snapshots=run_sensor_snapshots_from_payload(data.get("sensor_snapshots")),
        raw_capture_finalize=run_raw_capture_finalize_from_payload(
            data.get("raw_capture_finalize")
        ),
        finalization_stages=run_finalization_stages_from_payload(data.get("finalization_stages")),
        guided_phases=run_guided_phases_from_payload(data.get("guided_phases")),
        case_id=_text(data, "case_id"),
        sensor_mac=text_or_none(data.get("sensor_mac")),
        symptom=symptom_from_payload(data.get("symptom")),
        report_date=text_or_none(data.get("report_date")),
        language=language.lower() if language is not None else "en",
        wheel_circumference_m=reference_tire_circumference(data.get("reference_context")),
        recorded_utc_offset_seconds=coerce_utc_offset_seconds(
            data.get("recorded_utc_offset_seconds")
        ),
        start_time_unverified=bool(data.get("start_time_unverified", False)),
        start_clock=_run_start_clock_from_payload(data.get("start_clock")),
        start_time_corrected_by_s=as_float_or_none(data.get("start_time_corrected_by_s")),
        power_issues=_power_issues_from_payload(data.get("power_issues")),
        interrupted=bool(data.get("interrupted", False)),
    )


def run_metadata_to_json_object(metadata: RunMetadata) -> JsonObject:
    """Project typed run metadata to the canonical JSON-safe storage payload."""

    payload: JsonObject = {
        "record_type": metadata.record_type,
        "schema_version": metadata.schema_version,
        "run_id": metadata.run_id,
        "start_time_utc": metadata.start_time_utc,
        "end_time_utc": metadata.end_time_utc,
        "sensor_model": metadata.sensor_model,
        "firmware_version": metadata.firmware_version,
        "strength_algorithm_version": metadata.strength_algorithm_version,
        "peak_detector_version": metadata.peak_detector_version,
        "calibration_profile_id": metadata.calibration_profile_id,
        "vehicle_baseline_profile_id": metadata.vehicle_baseline_profile_id,
        "raw_sample_rate_hz": metadata.raw_sample_rate_hz,
        "configured_raw_sample_rate_hz": metadata.configured_raw_sample_rate_hz,
        "feature_interval_s": metadata.feature_interval_s,
        "fft_window_size_samples": metadata.fft_window_size_samples,
        "fft_window_type": metadata.fft_window_type,
        "peak_picker_method": metadata.peak_picker_method,
        "accel_scale_g_per_lsb": metadata.accel_scale_g_per_lsb,
        "incomplete_for_order_analysis": metadata.incomplete_for_order_analysis,
        "case_id": metadata.case_id,
        "sensor_mac": metadata.sensor_mac,
        "report_date": metadata.report_date,
        "language": metadata.language,
    }
    if metadata.recorded_utc_offset_seconds is not None:
        payload["recorded_utc_offset_seconds"] = metadata.recorded_utc_offset_seconds
    if metadata.start_time_unverified:
        payload["start_time_unverified"] = True
    if metadata.start_time_corrected_by_s is not None:
        payload["start_time_corrected_by_s"] = metadata.start_time_corrected_by_s
    if metadata.interrupted:
        payload["interrupted"] = True
    payload["analysis_settings_snapshot"] = analysis_settings_snapshot_to_metadata(
        metadata.analysis_settings,
    )
    if (car_metadata := run_car_metadata_to_json_object(metadata.car)) is not None:
        payload["active_car_snapshot"] = car_metadata
    if metadata.sensor_snapshots:
        payload["sensor_snapshots"] = [
            run_sensor_snapshot_to_json_object(snapshot) for snapshot in metadata.sensor_snapshots
        ]
    if metadata.raw_capture_finalize is not None:
        payload["raw_capture_finalize"] = metadata.raw_capture_finalize.to_json_object()
    if metadata.guided_phases:
        payload["guided_phases"] = [phase.to_json_object() for phase in metadata.guided_phases]
    if metadata.finalization_stages:
        payload["finalization_stages"] = [
            stage.to_json_object() for stage in metadata.finalization_stages
        ]
    if (symptom := symptom_to_json_object(metadata.symptom)) is not None:
        payload["symptom"] = symptom
    if metadata.wheel_circumference_m is not None:
        payload["reference_context"] = {"tire_circumference_m": metadata.wheel_circumference_m}
    if (start_clock := metadata.start_clock) is not None:
        payload["start_clock"] = {
            "boot_id": start_clock.boot_id,
            "monotonic_s": start_clock.monotonic_s,
        }
    if metadata.power_issues:
        payload["power_issues"] = list(metadata.power_issues)
    return payload


def reference_tire_circumference(payload: object) -> float | None:
    """The tire circumference a stored ``reference_context`` carries."""
    if not isinstance(payload, Mapping):
        return None
    return as_float_or_none(payload.get("tire_circumference_m"))


def symptom_from_payload(payload: object) -> Symptom | None:
    if not isinstance(payload, Mapping) or not (description := _text(payload, "description")):
        return None
    return Symptom(
        description=description,
        onset=_text(payload, "onset"),
        context=_text(payload, "context"),
    )


def symptom_to_json_object(symptom: Symptom | None) -> JsonObject | None:
    if symptom is None or symptom.is_unspecified:
        return None
    payload: JsonObject = {"description": symptom.description}
    if symptom.onset.strip():
        payload["onset"] = symptom.onset
    if symptom.context.strip():
        payload["context"] = symptom.context
    return payload


def run_sensor_snapshots_from_payload(payload: object) -> tuple[RunSensorMetadata, ...]:
    """Decode stored sensor snapshots (a list, or a map keyed by sensor id), by sensor id."""
    entries: list[tuple[object, object]]
    if isinstance(payload, Mapping):
        entries = [(sensor_id, entry) for sensor_id, entry in payload.items()]
    elif isinstance(payload, list):
        entries = [(None, entry) for entry in payload]
    else:
        return ()
    records = [
        snapshot
        for fallback_sensor_id, entry in entries
        if (snapshot := _run_sensor_snapshot_from_mapping(entry, fallback_sensor_id)) is not None
    ]
    records.sort(key=lambda snapshot: snapshot.sensor_id)
    return tuple(records)


def _run_sensor_snapshot_from_mapping(
    payload: object, fallback_sensor_id: object
) -> RunSensorMetadata | None:
    if not isinstance(payload, Mapping):
        return None
    sensor_id = (
        _text(payload, "sensor_id")
        or _text(payload, "client_id")
        or text_or_none(fallback_sensor_id)
        or ""
    )
    if not sensor_id:
        return None
    return RunSensorMetadata(
        sensor_id=sensor_id,
        display_name=_text(payload, "display_name") or _text(payload, "client_name"),
        location_code=_text(payload, "location_code"),
        mount_orientation=text_or_none(payload.get("mount_orientation")),
        sample_rate_hz=as_int_or_none(payload.get("sample_rate_hz")),
        firmware_version=text_or_none(payload.get("firmware_version")),
    )


def run_sensor_snapshot_to_json_object(snapshot: RunSensorMetadata) -> JsonObject:
    payload: JsonObject = {
        "sensor_id": snapshot.sensor_id,
        "display_name": snapshot.display_name,
        "location_code": snapshot.location_code,
    }
    if snapshot.mount_orientation is not None:
        payload["mount_orientation"] = snapshot.mount_orientation
    if snapshot.sample_rate_hz is not None:
        payload["sample_rate_hz"] = snapshot.sample_rate_hz
    if snapshot.firmware_version is not None:
        payload["firmware_version"] = snapshot.firmware_version
    return payload


def run_raw_capture_finalize_from_payload(payload: object) -> RunRawCaptureFinalize | None:
    if not isinstance(payload, Mapping):
        return None
    status = text_or_none(payload.get("status"))
    if status not in _RAW_CAPTURE_FINALIZE_STATUSES:
        return None
    return RunRawCaptureFinalize(
        status=cast(RawCaptureFinalizeStatus, status),
        queue_depth=as_int_or_none(payload.get("queue_depth")),
        error_summary=text_or_none(payload.get("error_summary")),
    )


def run_finalization_stages_from_payload(
    payload: object,
) -> tuple[RunFinalizationStageResult, ...]:
    if not isinstance(payload, list):
        return ()
    return tuple(
        stage for entry in payload if (stage := _run_finalization_stage(entry)) is not None
    )


def _run_finalization_stage(payload: object) -> RunFinalizationStageResult | None:
    if not isinstance(payload, Mapping):
        return None
    stage_name = _text(payload, "stage_name")
    status = text_or_none(payload.get("status"))
    if not stage_name or status not in _FINALIZATION_STAGE_STATUSES:
        return None
    diagnostic_context = payload.get("diagnostic_context")
    return RunFinalizationStageResult(
        stage_name=stage_name,
        status=cast(RunFinalizationStageStatus, status),
        duration_ms=max(0, as_int_or_none(payload.get("duration_ms")) or 0),
        artifacts_created=_texts(payload.get("artifacts_created")),
        warnings=_texts(payload.get("warnings")),
        diagnostic_context=diagnostic_context if is_json_object(diagnostic_context) else {},
    )


def _texts(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(text for entry in value if (text := text_or_none(entry)) is not None)


def run_guided_phases_from_payload(payload: object) -> tuple[RunGuidedPhase, ...]:
    """Decode stored guided test-drive steps, skipping malformed entries."""
    if not isinstance(payload, list):
        return ()
    phases: list[RunGuidedPhase] = []
    for entry in payload:
        if not isinstance(entry, Mapping):
            continue
        phase = entry.get("phase")
        start = as_float_or_none(entry.get("start_t_s"))
        if phase not in GUIDED_PHASES or start is None:
            continue
        phases.append(
            RunGuidedPhase(
                phase=phase,
                start_t_s=start,
                end_t_s=as_float_or_none(entry.get("end_t_s")),
            )
        )
    return tuple(phases)


def _power_issues_from_payload(payload: object) -> tuple[PowerIssue, ...]:
    """Decode persisted ``power_issues``; unknown entries are dropped."""

    if not isinstance(payload, list):
        return ()
    return tuple(issue for issue in POWER_ISSUES if issue in payload)


def _run_start_clock_from_payload(payload: object) -> RunStartClock | None:
    """Decode a persisted ``start_clock`` object; ``None`` when absent or malformed."""

    if not isinstance(payload, Mapping):
        return None
    boot_id = payload.get("boot_id")
    monotonic_s = payload.get("monotonic_s")
    if (
        not isinstance(boot_id, str)
        or not boot_id
        or isinstance(monotonic_s, bool)
        or not isinstance(monotonic_s, int | float)
    ):
        return None
    return RunStartClock(boot_id=boot_id, monotonic_s=float(monotonic_s))


def run_car_metadata_from_mapping(payload: object) -> RunCarMetadata | None:
    """Decode one raw mapping into the minimal persisted run-car metadata model."""

    if not isinstance(payload, Mapping):
        return None
    run_car = RunCarMetadata(
        car_id=text_or_none(payload.get("id")),
        name=text_or_none(payload.get("name")),
        car_type=text_or_none(payload.get("type")),
        variant=text_or_none(payload.get("variant")),
        order_reference_status=(
            car_order_reference_status_from_mapping(order_reference_status)
            if isinstance(
                (order_reference_status := payload.get("order_reference_status")),
                Mapping,
            )
            else None
        ),
        fuel_type=fuel_type_or_none(payload.get("fuel_type")),
        drive_layout=drive_layout_or_none(payload.get("drive_layout")),
        final_drive_axle=final_drive_axle_or_none(payload.get("final_drive_axle")),
        engine_profile=engine_profile_or_none(payload.get("engine_profile")),
    )
    if (
        run_car.car_id is None
        and run_car.name is None
        and run_car.car_type is None
        and run_car.variant is None
    ):
        return None
    return run_car


def run_car_metadata_to_json_object(run_car: RunCarMetadata | None) -> JsonObject | None:
    """Project typed run-car metadata into the canonical persisted JSON shape."""

    if run_car is None:
        return None
    payload: JsonObject = {
        "id": run_car.car_id,
        "name": run_car.name,
        "type": run_car.car_type,
        "variant": run_car.variant,
    }
    if run_car.order_reference_status is not None:
        payload["order_reference_status"] = cast(
            JsonObject,
            car_order_reference_status_payload_from_domain(run_car.order_reference_status),
        )
    if run_car.fuel_type is not None:
        payload["fuel_type"] = run_car.fuel_type
    if run_car.drive_layout is not None:
        payload["drive_layout"] = run_car.drive_layout
    if run_car.final_drive_axle is not None:
        payload["final_drive_axle"] = run_car.final_drive_axle
    if run_car.engine_profile is not None:
        payload["engine_profile"] = cast(JsonObject, engine_profile_payload(run_car.engine_profile))
    return payload
