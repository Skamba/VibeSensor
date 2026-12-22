"""Whether a run's data are good enough to diagnose from: the stored suitability checks.

Each check is language-neutral (an i18n reference); the report and History word it.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import numpy.typing as npt

from vibesensor.common.json_types import JsonObject
from vibesensor.common.json_utils import i18n_ref, payload_value_from_json
from vibesensor.recording.sample_columns import SampleColumns, rows_of_groups
from vibesensor.summary.contracts import RunSuitabilityCheck

_MIN_SENSOR_COUNT = 3
_FRAME_INTEGRITY = "SUITABILITY_CHECK_FRAME_INTEGRITY"
# From this share of the sensor's range an axis counts as clipped: 2 % for the
# quantisation near the limit.
_SATURATION_FRACTION = 0.98
_ADXL345_LIMIT_G = 16.0


def suitability_check(
    check_key: str, explanation: JsonObject, *, passed: bool = False
) -> RunSuitabilityCheck:
    """One stored check: a passed one or a warning."""
    return {
        "check_key": check_key,
        "state": "pass" if passed else "warn",
        "explanation": payload_value_from_json(explanation),
    }


def run_suitability_checks(
    *,
    steady_speed: bool,
    speed_sufficient: bool,
    manual_speed: bool,
    sensor_count: int,
    reference_complete: bool,
    saturated_samples: int,
    dropped_frames: int,
    overflow_drops: int,
    loose_mounts: int,
) -> list[RunSuitabilityCheck]:
    """The checks every run gets.

    Orders are told apart by how their frequency follows the speed, so the
    speed check passes only for a live speed that varied: not for a speed
    typed in by hand, nor for one held nearly constant. Only a found loose
    mount adds its check: a run without one may not have been checked at all
    (that needs three sensors and raw data).
    """
    speed_varied = speed_sufficient and not manual_speed and not steady_speed
    if speed_varied:
        speed = i18n_ref("SUITABILITY_SPEED_VARIATION_PASS")
    elif not speed_sufficient:
        speed = i18n_ref("SUITABILITY_SPEED_VARIATION_WARN")
    elif manual_speed:
        speed = i18n_ref("SUITABILITY_SPEED_VARIATION_MANUAL", manual_speed=1)
    else:
        speed = i18n_ref("SUITABILITY_SPEED_VARIATION_STEADY", steady_speed=1)
    covered = sensor_count >= _MIN_SENSOR_COUNT
    unsaturated = saturated_samples == 0
    intact = dropped_frames + overflow_drops == 0
    checks = [
        suitability_check("SUITABILITY_CHECK_SPEED_VARIATION", speed, passed=speed_varied),
        suitability_check(
            "SUITABILITY_CHECK_SENSOR_COVERAGE",
            i18n_ref(f"SUITABILITY_SENSOR_COVERAGE_{'PASS' if covered else 'WARN'}"),
            passed=covered,
        ),
        suitability_check(
            "SUITABILITY_CHECK_REFERENCE_COMPLETENESS",
            i18n_ref(
                f"SUITABILITY_REFERENCE_COMPLETENESS_{'PASS' if reference_complete else 'WARN'}"
            ),
            passed=reference_complete,
        ),
        suitability_check(
            "SUITABILITY_CHECK_SATURATION_AND_OUTLIERS",
            i18n_ref("SUITABILITY_SATURATION_PASS")
            if unsaturated
            else i18n_ref("SUITABILITY_SATURATION_WARN", sat_count=saturated_samples),
            passed=unsaturated,
        ),
        suitability_check(
            _FRAME_INTEGRITY,
            i18n_ref("SUITABILITY_FRAME_INTEGRITY_PASS")
            if intact
            else i18n_ref(
                "SUITABILITY_FRAME_INTEGRITY_WARN",
                total_dropped=dropped_frames,
                total_overflow=overflow_drops,
            ),
            passed=intact,
        ),
    ]
    if loose_mounts:
        checks.append(
            suitability_check(
                "SUITABILITY_CHECK_SENSOR_MOUNTS",
                i18n_ref("SUITABILITY_SENSOR_MOUNTS_WARN", loose_sensors=loose_mounts),
            )
        )
    return checks


def with_incomplete_raw_replay(
    checks: Sequence[RunSuitabilityCheck], *, partial: int, missing: int, gaps: int, overlaps: int
) -> list[RunSuitabilityCheck]:
    """*checks* with the frame-integrity check failed: the raw capture did not cover the run.

    Those moments were analysed from the stored summaries, so the report must
    not also say that no sensor data was lost. A check that already names lost
    frames stays as it is.
    """
    return [
        suitability_check(
            _FRAME_INTEGRITY,
            i18n_ref(
                "SUITABILITY_FRAME_INTEGRITY_REPLAY_WARN",
                total_dropped=0,
                total_overflow=0,
                replay_incomplete=1,
                replay_partial=partial,
                replay_missing=missing,
                replay_gaps=gaps,
                replay_overlaps=overlaps,
            ),
        )
        if check["check_key"] == _FRAME_INTEGRITY and check["state"] == "pass"
        else check
        for check in checks
    ]


def count_saturated_samples(samples: SampleColumns, sensor_model: str) -> int:
    """Count the samples with an axis at the sensor's limit (0 for an unknown sensor)."""
    if "adxl345" not in sensor_model.lower():
        return 0
    limit_g = _ADXL345_LIMIT_G * _SATURATION_FRACTION
    axes = (samples.accel_x_g, samples.accel_y_g, samples.accel_z_g)
    return int(np.count_nonzero(np.any([np.abs(axis) >= limit_g for axis in axes], axis=0)))


def frame_loss_counts(samples: SampleColumns) -> tuple[int, int]:
    """The frames dropped and the frames lost to a full queue, over all sensors."""
    sensor_id_of, sensor_ids = samples.sensor_ids()
    dropped = 0
    overflow = 0
    for sensor_id, rows in zip(
        sensor_ids, rows_of_groups(sensor_id_of, len(sensor_ids)), strict=True
    ):
        if sensor_id:
            dropped += counter_increase(samples.frames_dropped_total[rows])
            overflow += counter_increase(samples.queue_overflow_drops[rows])
    return dropped, overflow


def counter_increase(readings: npt.NDArray[np.generic]) -> int:
    """How far a cumulative counter rose over its *readings*; a restart counts from there."""
    return int(np.maximum(np.diff(readings.astype(np.float64)), 0.0).sum())
