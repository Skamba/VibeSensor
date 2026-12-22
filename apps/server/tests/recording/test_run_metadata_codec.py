"""Run metadata as History stores it, today's shape and older ones."""

from __future__ import annotations

import pytest

from vibesensor.common.json_utils import safe_json_dumps
from vibesensor.recording.run_metadata import (
    run_metadata_from_json,
    run_metadata_from_mapping,
    run_metadata_to_json_object,
)
from vibesensor.recording.run_schema import RunCarMetadata, RunGuidedPhase

_MINIMAL = {
    "run_id": "run-1",
    "start_time_utc": "2026-01-01T00:00:00Z",
    "sensor_model": "ADXL345",
}

# Every key a run can store.
_COMPLETE = {
    **_MINIMAL,
    "end_time_utc": "2026-01-01T00:05:00Z",
    "firmware_version": "1.2.3",
    "strength_algorithm_version": "strength-db-scalar-v1",
    "peak_detector_version": "peak-band-rms-v1",
    "calibration_profile_id": "noise-floor-p20-v1",
    "vehicle_baseline_profile_id": "car-1",
    "raw_sample_rate_hz": 800,
    "configured_raw_sample_rate_hz": 800,
    "feature_interval_s": 0.25,
    "fft_window_size_samples": 2048,
    "fft_window_type": "hann",
    "peak_picker_method": "canonical_strength_metrics_module",
    "accel_scale_g_per_lsb": 0.004,
    "incomplete_for_order_analysis": True,
    "report_date": "2026-01-02",
    "language": "nl",
    "recorded_utc_offset_seconds": 3600,
    "start_time_unverified": True,
    "start_time_corrected_by_s": 86400.0,
    "interrupted": True,
    "active_car_snapshot": {
        "id": "car-1",
        "name": "Track Car",
        "type": "coupe",
        "variant": "sport",
        "order_reference_status": {
            "selection_source_status": "manual_entry",
            "tire_dimensions_confidence": "user_confirmed",
            "final_drive_ratio_confidence": "user_confirmed",
            "current_gear_ratio_confidence": "user_confirmed",
            "requires_manual_confirmation": False,
        },
        "fuel_type": "PHEV",
        "drive_layout": "AWD",
        "final_drive_axle": "front",
        "engine_profile": {"layout": "inline", "cylinders": 3},
    },
    "sensor_snapshots": [
        {
            "sensor_id": "sensor-a",
            "display_name": "Front left",
            "location_code": "front_left_wheel",
            "mount_orientation": "radial",
            "sample_rate_hz": 800,
            "firmware_version": "1.2.3",
        }
    ],
    "raw_capture_finalize": {
        "status": "timeout",
        "queue_depth": 3,
        "error_summary": "slow flush",
    },
    "guided_phases": [
        {"phase": "sweep", "start_t_s": 2.0, "end_t_s": 30.5},
        {"phase": "coast_down", "start_t_s": 30.5},
    ],
    "finalization_stages": [
        {
            "stage_name": "FinalizeRawCaptureStage",
            "status": "degraded",
            "duration_ms": 12,
            "artifacts_created": ["raw_capture_manifest"],
            "warnings": ["raw capture finalize timed out"],
            "diagnostic_context": {"queue_depth": 3},
        }
    ],
    "start_clock": {"boot_id": "boot-1", "monotonic_s": 12.5},
    "power_issues": ["undervoltage"],
}


def test_every_stored_key_survives_the_round_trip() -> None:
    metadata = run_metadata_from_json(safe_json_dumps(_COMPLETE))
    stored = run_metadata_to_json_object(metadata)

    assert stored.pop("analysis_settings_snapshot")
    assert stored == _COMPLETE
    # The keys above are all of RunMetadata's fields, so a new field needs its key here.
    assert len(_COMPLETE) + 1 == len(type(metadata).__dataclass_fields__)


def test_a_minimal_run_reads_as_unknown_values_and_stores_no_optional_sections() -> None:
    metadata = run_metadata_from_mapping(_MINIMAL)

    assert metadata.calibration_profile_id is None
    assert metadata.car is None
    assert metadata.sensor_snapshots == ()
    assert metadata.guided_phases == ()
    assert metadata.incomplete_for_order_analysis is False
    assert metadata.language == "en"
    assert (
        not {
            "active_car_snapshot",
            "sensor_snapshots",
            "raw_capture_finalize",
            "guided_phases",
            "finalization_stages",
            "start_clock",
            "power_issues",
        }
        & run_metadata_to_json_object(metadata).keys()
    )


def test_keys_older_versions_stored_are_dropped() -> None:
    metadata = run_metadata_from_mapping(
        {
            **_MINIMAL,
            "record_type": 123,
            "schema_version": "v2-jsonl",
            "case_id": "case-1",
            "symptom": {"description": "whine under load"},
            "reference_context": {"tire_circumference_m": 2.2},
            # Older runs stored the tires flat; only the settings snapshot counts.
            "tire_width_mm": 255.0,
            "tire_aspect_pct": 40.0,
            "rim_in": 19.0,
        }
    )

    assert metadata == run_metadata_from_mapping(_MINIMAL)
    assert metadata.tire_circumference_m is None


def test_numbers_that_are_not_finite_read_as_unknown() -> None:
    metadata = run_metadata_from_mapping(
        {**_MINIMAL, "raw_sample_rate_hz": float("nan"), "feature_interval_s": float("inf")}
    )

    assert metadata.raw_sample_rate_hz is None
    assert metadata.feature_interval_s is None


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param(
            {"sensor-b": {"client_name": "Rear", "sample_rate_hz": "800"}, "bad": "skip"},
            id="map-by-id-with-client-names",
        ),
        pytest.param(
            [{"client_id": "sensor-b", "client_name": "Rear", "sample_rate_hz": 800}],
            id="list-with-client-names",
        ),
    ],
)
def test_older_sensor_snapshots_are_read(stored: object) -> None:
    metadata = run_metadata_from_mapping({**_MINIMAL, "sensor_snapshots": stored})

    [snapshot] = metadata.sensor_snapshots
    assert (snapshot.sensor_id, snapshot.display_name) == ("sensor-b", "Rear")
    assert (snapshot.sample_rate_hz, snapshot.mount_orientation) == (800, None)


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ({}, None),
        ("bad", None),
        (
            {"id": "car-1", "name": "Car", "aspects": {"tire_width_mm": 245.0}},
            RunCarMetadata(car_id="car-1", name="Car"),
        ),
    ],
    ids=["empty", "not-a-mapping", "older-car-with-aspects"],
)
def test_a_car_needs_an_identity_and_keeps_only_known_keys(
    stored: object, expected: RunCarMetadata | None
) -> None:
    metadata = run_metadata_from_mapping({**_MINIMAL, "active_car_snapshot": stored})

    assert metadata.car == expected


def test_malformed_list_entries_and_unknown_codes_are_skipped() -> None:
    metadata = run_metadata_from_mapping(
        {
            **_MINIMAL,
            "raw_capture_finalize": {"status": "unknown"},
            "finalization_stages": [
                {"stage_name": "Kept", "status": "ok", "duration_ms": -4},
                {"stage_name": "", "status": "ok", "duration_ms": 1},
                {"stage_name": "BadStatus", "status": "unknown", "duration_ms": 1},
            ],
            "guided_phases": [
                {"phase": "sweep", "start_t_s": 2.0},
                {"phase": "launch", "start_t_s": 40.0},
                {"phase": "hold"},
            ],
            "power_issues": ["overheated", "gremlins"],
            "start_clock": {"boot_id": "boot-1"},
        }
    )

    assert metadata.raw_capture_finalize is None
    assert [(stage.stage_name, stage.duration_ms) for stage in metadata.finalization_stages] == [
        ("Kept", 0)
    ]
    assert metadata.guided_phases == (RunGuidedPhase("sweep", 2.0),)
    assert metadata.power_issues == ("overheated",)
    assert metadata.start_clock is None
