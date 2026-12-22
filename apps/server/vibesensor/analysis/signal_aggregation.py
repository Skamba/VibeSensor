"""Vibration statistics of a run by driving phase, speed bin and sensor location."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np
import numpy.typing as npt

from vibesensor.analysis._sensor_locations import (
    location_labels,
    locations_connected_throughout_run,
)
from vibesensor.analysis.math_utils import mean_or_zero
from vibesensor.analysis.run_suitability import counter_increase
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.domain.finding import speed_band_sort_key
from vibesensor.dsp.vibration_strength import percentile
from vibesensor.recording.sample_columns import SampleColumns, rows_of_groups
from vibesensor.summary.contracts import (
    LocationIntensitySummaryResponse,
    PhaseIntensityStatsResponse,
    PhaseSpeedBreakdownRow,
    SpeedBreakdownRow,
    StrengthBucketDistributionResponse,
)

if TYPE_CHECKING:
    from vibesensor.analysis.drive_table import DriveTable
    from vibesensor.recording.run_schema import RunMetadata

# A location with at most this share of the best one's windows is thinly covered.
_LOW_COVERAGE_RATIO = 0.20
_MIN_WINDOWS_FOR_COVERAGE = 5


def phase_speed_breakdown(
    samples: SampleColumns,
    per_sample_phases: Sequence[DrivingPhase],
) -> list[PhaseSpeedBreakdownRow]:
    """Vibration statistics by driving phase."""
    counts = Counter(per_sample_phases)
    speeds: dict[DrivingPhase, list[float]] = defaultdict(list)
    amps: dict[DrivingPhase, list[float]] = defaultdict(list)
    for phase, speed, amp in zip(
        per_sample_phases,
        samples.speed_kmh.tolist(),
        samples.vibration_strength_db.tolist(),
        strict=True,
    ):
        # NaN stands for none: it is not over 0, nor equal to itself.
        if speed > 0:
            speeds[phase].append(speed)
        if amp == amp:
            amps[phase].append(amp)
    return [
        {
            "phase": phase.value,
            "count": counts[phase],
            "mean_speed_kmh": _mean(speeds[phase]),
            "max_speed_kmh": max(speeds[phase], default=None),
            "mean_vibration_strength_db": _mean(amps[phase]),
            "max_vibration_strength_db": max(amps[phase], default=None),
        }
        for phase in DrivingPhase
        if phase in counts
    ]


def _mean(values: Sequence[float]) -> float | None:
    return mean_or_zero(values) if values else None


def speed_breakdown(samples: SampleColumns, table: DriveTable) -> list[SpeedBreakdownRow]:
    """Vibration statistics by speed bin (*table* is *samples* as a drive table)."""
    strength_db = samples.vibration_strength_db
    bins = sorted(
        zip(
            table.speed_bins, rows_of_groups(table.speed_bin_of, len(table.speed_bins)), strict=True
        ),
        key=lambda found: speed_band_sort_key(found[0]),
    )
    rows: list[SpeedBreakdownRow] = []
    for label, bin_rows in bins:
        amps = strength_db[bin_rows]
        values: list[float] = amps[~np.isnan(amps)].tolist()
        rows.append(
            {
                "speed_range": label,
                "count": int(bin_rows.size),
                "mean_vibration_strength_db": _mean(values),
                "max_vibration_strength_db": max(values, default=None),
            },
        )
    return rows


def sensor_intensity_by_location(
    samples: SampleColumns,
    metadata: RunMetadata,
    per_sample_phases: Sequence[DrivingPhase],
) -> list[LocationIntensitySummaryResponse]:
    """How strong the vibration was at each sensor location: the best covered, loudest first."""
    label_of, labels = location_labels(samples, metadata)
    connected = locations_connected_throughout_run(samples, metadata=metadata)
    strength_db = samples.vibration_strength_db
    located = sorted(
        (location, rows, rows[~np.isnan(strength_db[rows])])
        for location, rows in zip(labels, rows_of_groups(label_of, len(labels)), strict=True)
        if location
    )
    most_rows = max((rows.size for _location, rows, _used in located), default=0)
    most_used = max((used.size for _location, _rows, used in located), default=0)
    result: list[LocationIntensitySummaryResponse] = []
    for location, rows, used in located:
        values: list[float] = strength_db[used].tolist()
        ordered = sorted(values)
        coverage = rows.size / most_rows
        usable_coverage = used.size / most_used if most_used else 0.0
        by_phase: dict[str, list[float]] = defaultdict(list)
        for row, amp in zip(used.tolist(), values, strict=True):
            by_phase[per_sample_phases[row].value].append(amp)
        phase_intensity: dict[str, PhaseIntensityStatsResponse] = {
            phase: {
                "count": len(amps),
                "mean_intensity_db": mean_or_zero(amps),
                "max_intensity_db": max(amps),
            }
            for phase, amps in by_phase.items()
        }
        result.append(
            {
                "location": location,
                "partial_coverage": location not in connected,
                "sample_count": rows.size,
                "sample_coverage_ratio": coverage,
                "sample_coverage_warning": (
                    most_rows >= _MIN_WINDOWS_FOR_COVERAGE and coverage <= _LOW_COVERAGE_RATIO
                ),
                "usable_sample_count": used.size,
                "usable_sample_coverage_ratio": usable_coverage,
                "usable_sample_coverage_warning": (
                    most_used >= _MIN_WINDOWS_FOR_COVERAGE
                    and usable_coverage <= _LOW_COVERAGE_RATIO
                ),
                "mean_intensity_db": _mean(values),
                "p50_intensity_db": percentile(ordered, 0.50) if values else None,
                "p95_intensity_db": percentile(ordered, 0.95) if values else None,
                "max_intensity_db": max(values, default=None),
                "dropped_frames_delta": _counter_increase_at(
                    samples, rows, samples.frames_dropped_total
                ),
                "queue_overflow_drops_delta": _counter_increase_at(
                    samples, rows, samples.queue_overflow_drops
                ),
                "strength_bucket_distribution": _bucket_distribution(samples, used),
                "phase_intensity": phase_intensity or None,
            }
        )
    result.sort(
        key=lambda row: (
            not row["partial_coverage"],
            not row["usable_sample_coverage_warning"],
            row["p95_intensity_db"] or 0.0,
            row["max_intensity_db"] or 0.0,
        ),
        reverse=True,
    )
    return result


def _counter_increase_at(
    samples: SampleColumns, rows: npt.NDArray[np.intp], counter: npt.NDArray[np.generic]
) -> int:
    """How far the cumulative *counter* rose over *rows*, sensor by sensor in time order.

    Two sensors' counters interleaved in time would read as increases.
    """
    sensor_id_of, sensor_ids = samples.sensor_ids()
    increase = 0
    for of_sensor in rows_of_groups(sensor_id_of[rows], len(sensor_ids)):
        sensor_rows = rows[of_sensor]
        in_time = sensor_rows[np.argsort(samples.t_s[sensor_rows], kind="stable")]
        increase += counter_increase(counter[in_time])
    return increase


def _bucket_distribution(
    samples: SampleColumns, rows: npt.NDArray[np.intp]
) -> StrengthBucketDistributionResponse:
    """How *rows* spread over the strength levels l0 to l5."""
    counts = {f"l{level}": 0 for level in range(6)}
    codes = samples.strength_bucket_of[rows]
    for code in codes[codes >= 0].tolist():
        counts[samples.strength_buckets[code]] += 1
    total = sum(counts.values())

    def percent(level: str) -> float:
        return counts[level] / total * 100.0 if total else 0.0

    return {
        "total": total,
        "counts": counts,
        "percent_time_l0": percent("l0"),
        "percent_time_l1": percent("l1"),
        "percent_time_l2": percent("l2"),
        "percent_time_l3": percent("l3"),
        "percent_time_l4": percent("l4"),
        "percent_time_l5": percent("l5"),
    }
