"""Pure computation helpers for run statistics.

Side-effect-free, independently testable functions extracted from
``run_analysis.py``: sensor saturation, run timing, frame
integrity, and speed/phase preparation.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np

from vibesensor.analysis._counters import counter_delta
from vibesensor.analysis._sample_metrics import sensor_limit_g
from vibesensor.analysis.constants import SPEED_COVERAGE_MIN_PCT, SPEED_MIN_POINTS
from vibesensor.analysis.phase_segmentation import PhaseSegment, segment_run_phases
from vibesensor.analysis.speed_profile_helpers import speed_stats
from vibesensor.common.time_utils import parse_iso8601
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.domain.speed_profile_summary import SpeedProfileSummary
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sample_columns import SampleColumns, rows_of_groups

# ── Constants ────────────────────────────────────────────────────────────

# Fraction of sensor ADC limit above which a sample is considered clipping.
# 2% headroom accounts for quantization effects near the ADC rail.
_SATURATION_FRACTION = 0.98

# ── Sensor saturation ────────────────────────────────────────────────────


def count_saturated_samples(samples: SampleColumns, sensor_model: object) -> int:
    """Count the samples with an axis at the sensor's limit (0 for an unknown sensor)."""
    sensor_limit = sensor_limit_g(sensor_model)
    if sensor_limit is None:
        return 0
    sat_threshold = sensor_limit * _SATURATION_FRACTION
    x, y, z = samples.accel_x_g, samples.accel_y_g, samples.accel_z_g
    return int(
        np.count_nonzero(
            (np.abs(x) >= sat_threshold)
            | (np.abs(y) >= sat_threshold)
            | (np.abs(z) >= sat_threshold)
        )
    )


# ── Frame integrity ──────────────────────────────────────────────────────


def compute_frame_integrity_counts(samples: SampleColumns) -> tuple[int, int]:
    """Compute ``(total_dropped, total_overflow)`` across all sensors."""
    sensor_id_of, sensor_ids = samples.sensor_ids()
    dropped = samples.frames_dropped_total
    overflow = samples.queue_overflow_drops
    total_dropped = 0
    total_overflow = 0
    for sensor_id, rows in zip(
        sensor_ids, rows_of_groups(sensor_id_of, len(sensor_ids)), strict=True
    ):
        if sensor_id:
            total_dropped += counter_delta(dropped[rows].tolist())
            total_overflow += counter_delta(overflow[rows].tolist())
    return total_dropped, total_overflow


# ── Speed and phase preparation ──────────────────────────────────────────


def prepare_speed_and_phases(
    samples: SampleColumns,
) -> tuple[list[float], SpeedProfileSummary, float, bool, list[DrivingPhase], list[PhaseSegment]]:
    """Compute speed stats and phase segmentation shared by multiple entry points."""
    speed_values: list[float] = samples.speed_kmh[samples.speed_kmh > 0].tolist()
    stats = speed_stats(speed_values)
    speed_non_null_pct = (len(speed_values) / len(samples) * 100.0) if len(samples) else 0.0
    speed_sufficient = (
        speed_non_null_pct >= SPEED_COVERAGE_MIN_PCT and len(speed_values) >= SPEED_MIN_POINTS
    )
    per_sample_phases, phase_segments = segment_run_phases(samples)
    return (
        speed_values,
        stats,
        speed_non_null_pct,
        speed_sufficient,
        per_sample_phases,
        phase_segments,
    )


# ── Run timing ───────────────────────────────────────────────────────────


def compute_run_timing(
    context: RunMetadata,
    samples: SampleColumns,
) -> tuple[str, float]:
    """The run's id and its duration, from its start and end times or its samples."""
    run_id = context.run_id
    start_ts = parse_iso8601(context.start_time_utc)
    end_ts = parse_iso8601(context.end_time_utc)
    # The latest sample time, a sample without one (or at -0.0) at 0.0.
    sample_max_t = (
        float(np.max(np.where(np.isnan(samples.t_s) | (samples.t_s == 0.0), 0.0, samples.t_s)))
        if len(samples)
        else 0.0
    )

    if end_ts is None and len(samples) and start_ts is not None:
        end_ts = start_ts + timedelta(seconds=sample_max_t)
    duration_s = 0.0
    if start_ts is not None and end_ts is not None:
        duration_s = max(0.0, (end_ts - start_ts).total_seconds())
    elif len(samples):
        duration_s = sample_max_t

    return run_id, duration_s
