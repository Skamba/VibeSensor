"""RunMetadata's mapping codec."""

from __future__ import annotations

from vibesensor.recording.run_metadata import (
    run_metadata_from_mapping,
    run_metadata_to_json_object,
)
from vibesensor.recording.run_metadata_builder import create_run_metadata


class TestRunMetadata:
    def test_create(self) -> None:
        rm = create_run_metadata(
            run_id="r1",
            start_time_utc="2025-01-01T00:00:00Z",
            sensor_model="ADXL345",
            vehicle_baseline_profile_id="car-profile-1",
            raw_sample_rate_hz=800,
            feature_interval_s=1.0,
            fft_window_size_samples=1024,
            accel_scale_g_per_lsb=0.004,
        )
        assert rm.run_id == "r1"
        assert rm.sensor_model == "ADXL345"
        assert rm.accel_scale_g_per_lsb == 0.004
        assert rm.calibration_profile_id == "noise-floor-p20-v1"

    def test_from_dict_minimal(self) -> None:
        rm = run_metadata_from_mapping({"run_id": "r2", "sensor_model": "TEST"})
        assert rm.run_id == "r2"
        assert rm.sensor_model == "TEST"

    def test_from_dict_nan_fields(self) -> None:
        rm = run_metadata_from_mapping(
            {
                "run_id": "r3",
                "raw_sample_rate_hz": float("nan"),
                "feature_interval_s": float("inf"),
            },
        )
        assert rm.raw_sample_rate_hz is None
        assert rm.feature_interval_s is None

    def test_roundtrip(self) -> None:
        rm = create_run_metadata(
            run_id="r4",
            start_time_utc="2025-01-01T00:00:00Z",
            sensor_model="X",
            vehicle_baseline_profile_id="car-profile-1",
            raw_sample_rate_hz=400,
            feature_interval_s=0.5,
            fft_window_size_samples=512,
            accel_scale_g_per_lsb=0.002,
        )
        d = run_metadata_to_json_object(rm)
        rm2 = run_metadata_from_mapping(d)
        assert rm2 == rm
        assert rm2.strength_algorithm_version == "strength-db-scalar-v1"
        assert rm2.peak_detector_version == "peak-band-rms-v1"
        assert rm2.calibration_profile_id == "noise-floor-p20-v1"
        assert rm2.vehicle_baseline_profile_id == "car-profile-1"
