"""Report JSONL record and analysis sample builders."""

from __future__ import annotations

from typing import Any

from test_support.analysis import summarize_sensor_frames
from test_support.core import canonicalize_run_context_metadata
from vibesensor.analysis._run_input import normalize_run_metadata
from vibesensor.domain.locations import location_code_for_label
from vibesensor.recording.run_metadata import (
    run_metadata_from_mapping,
    run_metadata_to_json_object,
)
from vibesensor.recording.run_metadata_builder import create_run_metadata
from vibesensor.recording.sensor_frame_fields import sensor_frame_from_mapping
from vibesensor.summary.contracts import AnalysisSummary

RUN_END = {"record_type": "run_end", "schema_version": "v2-jsonl", "run_id": "run-01"}


def report_run_metadata(
    run_id: str = "run-01",
    *,
    raw_sample_rate_hz: int | None = 800,
    accel_scale_g_per_lsb: float | None = 1.0 / 256.0,
    **kwargs: Any,
) -> dict[str, Any]:
    """Return canonical report JSONL run_metadata with overridable fields."""
    metadata: dict[str, Any] = {
        "record_type": "run_metadata",
        "schema_version": "v2-jsonl",
        "run_id": run_id,
        "start_time_utc": "2026-02-15T12:00:00+00:00",
        "end_time_utc": "2026-02-15T12:01:00+00:00",
        "sensor_model": "ADXL345",
        "raw_sample_rate_hz": raw_sample_rate_hz,
        "feature_interval_s": 0.5,
        "fft_window_size_samples": 2048,
        "fft_window_type": "hann",
        "peak_picker_method": "max_peak_amp_across_axes",
        "accel_scale_g_per_lsb": accel_scale_g_per_lsb,
        "units": {
            "t_s": "s",
            "speed_kmh": "km/h",
            "accel_x_g": "g",
            "accel_y_g": "g",
            "accel_z_g": "g",
            "vibration_strength_db": "dB",
        },
        "amplitude_definitions": {
            "vibration_strength_db": {
                "statistic": "Peak band RMS vs noise floor",
                "units": "dB",
                "definition": "20*log10((peak_band_rms + eps) / (floor + eps))",
            },
        },
        "incomplete_for_order_analysis": raw_sample_rate_hz is None,
    }
    metadata.update(kwargs)
    return canonicalize_run_context_metadata(metadata)


def report_sample(
    idx: int,
    *,
    speed_kmh: float | None,
    dominant_freq_hz: float,
    peak_amp_g: float,
    run_id: str = "run-01",
    sensor_id: str = "c1",
    sensor_name: str = "front-left wheel",
    vibration_strength_db: float = 22.0,
    strength_bucket: str = "l2",
    add_index_accel_offset: bool = False,
    include_secondary_peak: bool = False,
) -> dict[str, Any]:
    """Return canonical report JSONL sample record with optional variants.

    ``speed_kmh`` may be ``None`` for missing-speed scenarios.
    """
    accel_scale = float(idx) if add_index_accel_offset else 0.0
    peaks = [
        {
            "hz": dominant_freq_hz,
            "amp": peak_amp_g,
            "vibration_strength_db": vibration_strength_db,
            "strength_bucket": strength_bucket,
        },
    ]
    if include_secondary_peak:
        peaks.append(
            {
                "hz": dominant_freq_hz + 8.0,
                "amp": peak_amp_g * 0.45,
                "vibration_strength_db": 14.0,
                "strength_bucket": None,
            },
        )
    return {
        "record_type": "sample",
        "schema_version": "v2-jsonl",
        "run_id": run_id,
        "timestamp_utc": f"2026-02-15T12:00:{idx:02d}+00:00",
        "t_s": idx * 0.5,
        "sensor_id": sensor_id,
        "sensor_name": sensor_name,
        "speed_kmh": speed_kmh,
        "gps_speed_kmh": speed_kmh,
        "engine_rpm": None,
        "gear": None,
        "accel_x_g": 0.03 + (accel_scale * 0.0005),
        "accel_y_g": 0.02 + (accel_scale * 0.0003),
        "accel_z_g": 0.01 + (accel_scale * 0.0002),
        "dominant_freq_hz": dominant_freq_hz,
        "dominant_axis": "x",
        "top_peaks": peaks,
        "vibration_strength_db": vibration_strength_db,
        "strength_bucket": strength_bucket,
    }


def analysis_metadata(**overrides: Any) -> dict[str, Any]:
    """Return shared metadata defaults for report-analysis unit tests."""
    defaults = {
        "run_id": "test-run",
        "start_time_utc": "2025-01-01T00:00:00+00:00",
        "sensor_model": "ADXL345",
        "raw_sample_rate_hz": 200,
        "feature_interval_s": 0.5,
        "fft_window_size_samples": 256,
        "accel_scale_g_per_lsb": 1.0 / 256.0,
        "tire_width_mm": 285.0,
        "tire_aspect_pct": 30.0,
        "rim_in": 21.0,
        "final_drive_ratio": 3.08,
        "current_gear_ratio": 0.64,
    }
    defaults.update(overrides)
    valid_keys = create_run_metadata.__code__.co_varnames
    metadata = run_metadata_to_json_object(
        create_run_metadata(**{k: v for k, v in defaults.items() if k in valid_keys}),
    )
    metadata.update(
        canonicalize_run_context_metadata(
            {k: v for k, v in defaults.items() if k not in valid_keys}
        )
    )
    return metadata


def diagnostics_context(
    metadata: dict[str, object] | None = None,
    **overrides: object,
):
    """Return canonical typed diagnostics metadata for tests."""
    raw_metadata: dict[str, object] = dict(metadata or {})
    raw_metadata.update(overrides)
    return normalize_run_metadata(run_metadata_from_mapping(raw_metadata), file_name="test")


def analysis_sample(
    t_s: float,
    speed_kmh: float,
    amp: float = 0.01,
    *,
    vibration_strength_db: float = 20.0,
    strength_bucket: str = "l2",
    sensor_name: str = "Front Left",
) -> dict[str, Any]:
    """Return shared default sample for report-analysis tests."""
    return analysis_sample_with_peaks(
        t_s,
        speed_kmh,
        [{"hz": 15.0, "amp": amp}],
        vibration_strength_db=vibration_strength_db,
        strength_bucket=strength_bucket,
        sensor_name=sensor_name,
    )


def analysis_sample_with_peaks(
    t_s: float,
    speed_kmh: float,
    peaks: list[dict[str, Any]],
    *,
    vibration_strength_db: float = 20.0,
    strength_bucket: str = "l2",
    sensor_name: str = "Front Left",
    strength_floor_amp_g: float | None = None,
) -> dict[str, Any]:
    """Return shared sample builder that supports explicit peaks per sample."""
    dominant = peaks[0] if peaks else {"hz": 10.0, "amp": 0.01}
    sample: dict[str, Any] = {
        "record_type": "sample",
        "t_s": t_s,
        "speed_kmh": speed_kmh,
        "accel_x_g": dominant["amp"],
        "accel_y_g": dominant["amp"],
        "accel_z_g": dominant["amp"],
        "dominant_freq_hz": dominant["hz"],
        "vibration_strength_db": vibration_strength_db,
        "strength_bucket": strength_bucket,
        "top_peaks": [
            {
                "hz": p["hz"],
                "amp": p["amp"],
                "vibration_strength_db": p.get("vibration_strength_db", vibration_strength_db),
                "strength_bucket": p.get("strength_bucket", strength_bucket),
            }
            for p in peaks
        ],
        "sensor_name": sensor_name,
    }
    # A sensor named after a location is a placed one (see ``make_sample``).
    if location := location_code_for_label(sensor_name):
        sample["location"] = location
    if strength_floor_amp_g is not None:
        sample["strength_floor_amp_g"] = strength_floor_amp_g
    return sample


def sample_log_records(n_samples: int = 20, speed: float = 85.0) -> list[dict[str, Any]]:
    """A small run's records (metadata, samples with precomputed strength metrics, run end)."""
    metadata = run_metadata_to_json_object(
        create_run_metadata(
            run_id="test-run",
            start_time_utc="2025-01-01T00:00:00+00:00",
            sensor_model="ADXL345",
            raw_sample_rate_hz=200,
            feature_interval_s=0.5,
            fft_window_size_samples=256,
            accel_scale_g_per_lsb=1.0 / 256.0,
        ),
    )
    samples = [analysis_sample(float(i) * 0.5, speed, 0.01 + i * 0.001) for i in range(n_samples)]
    end = {
        "record_type": "run_end",
        "schema_version": "v2-jsonl",
        "run_id": "test-run",
        "end_time_utc": "2025-01-01T00:10:00+00:00",
    }
    return [metadata, *samples, end]


def make_order_finding_samples(
    n: int,
    speed_kmh: float,
    wheel_hz: float,
    *,
    amp: float = 0.05,
    floor_amp: float = 0.002,
) -> list[dict]:
    """Build minimal samples that produce a matched wheel-order peak."""
    return [
        {
            "t_s": float(i),
            "speed_kmh": speed_kmh,
            "vibration_strength_db": 30.0,
            "strength_floor_amp_g": floor_amp,
            "top_peaks": [{"hz": wheel_hz, "amp": amp}],
            "location": "front_left",
        }
        for i in range(n)
    ]


def summarize_records(
    records: list[dict],
    *,
    lang: str | None = None,
) -> AnalysisSummary:
    """Analyse run-log style records (metadata, samples, optional run end) in memory."""
    # The metadata record is the one marked so, or the one carrying no record type.
    metadata = next(
        record for record in records if record.get("record_type", "run_metadata") == "run_metadata"
    )
    end = next((record for record in records if record.get("record_type") == "run_end"), None)
    if end is not None and end.get("end_time_utc") and not metadata.get("end_time_utc"):
        metadata = {**metadata, "end_time_utc": end["end_time_utc"]}
    samples = [record for record in records if record.get("record_type") == "sample"]
    return summarize_sensor_frames(
        run_metadata_from_mapping(metadata),
        [
            sensor_frame_from_mapping(sample, strict=True, source="sample record")
            for sample in samples
        ],
        lang=lang,
    )
