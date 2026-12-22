"""A sample as a stored row and as exported JSON; corrupt rows: tests/history."""

from __future__ import annotations

import dataclasses

import pytest
from test_support.sensor_frames import sensor_frame_from_mapping
from test_support.synthetic_samples import make_sample

from vibesensor.domain.strength_metrics import StrengthPeak
from vibesensor.recording.sensor_frame_fields import (
    sensor_frame_to_json_object,
    sensor_frame_to_row,
    sensor_frames_from_rows,
)

_PEAK = {
    "hz": 31.0,
    "amp": 0.11,
    "vibration_strength_db": 18.0,
    "strength_bucket": "l3",
    "local_floor_amp_g": 0.004,
}


def test_a_frame_survives_the_row_and_the_json_object() -> None:
    frame = sensor_frame_from_mapping(
        make_sample(
            t_s=1.5,
            speed_kmh=72.0,
            sensor_name="FL",
            top_peaks=[_PEAK, {"hz": 62.0, "amp": 0.05}],
            # A signal at the noise floor: a measurement, not a missing one.
            vibration_strength_db=0.0,
            strength_floor_amp_g=0.01,
            strength_peak_amp_g=0.11,
            dominant_freq_hz=31.0,
            engine_rpm=2100.0,
            location="front_left",
        )
    )

    assert frame.vibration_strength_db == 0.0
    assert frame.top_peaks == (
        StrengthPeak(31.0, 0.11, 18.0, "l3", 0.004),
        StrengthPeak(62.0, 0.05),
    )
    assert sensor_frames_from_rows([sensor_frame_to_row(frame)]) == [frame]
    exported = sensor_frame_to_json_object(frame)
    # A peak is exported without the fields it does not have.
    assert exported["top_peaks"] == [_PEAK, {"hz": 62.0, "amp": 0.05}]
    assert sensor_frame_from_mapping(exported) == frame


def test_an_empty_row_gives_an_empty_frame() -> None:
    frame = sensor_frame_from_mapping({"run_id": "x"})

    assert (frame.run_id, frame.sensor_id) == ("x", "")
    assert (frame.speed_kmh, frame.strength_bucket) == (None, None)
    assert (frame.frames_dropped_total, frame.top_peaks) == (0, ())


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_a_float_that_is_not_finite_is_stored_as_none(value: float) -> None:
    frame = dataclasses.replace(sensor_frame_from_mapping({}), speed_kmh=value)

    assert value not in sensor_frame_to_row(frame)
    assert sensor_frames_from_rows([sensor_frame_to_row(frame)])[0].speed_kmh is None


def test_only_the_valid_ones_of_the_first_ten_stored_peaks_are_kept() -> None:
    peaks = [
        {"hz": 25.0, "amp": 0.05},
        {"hz": -1.0, "amp": 0.03},
        {"hz": 30.0, "amp": None},
        {"hz": 0.0, "amp": 0.01},
        *({"hz": float(hz), "amp": 0.01} for hz in range(101, 120)),
    ]

    frame = sensor_frame_from_mapping({"top_peaks": peaks})

    assert [peak.hz for peak in frame.top_peaks] == [25.0, *range(101, 107)]
