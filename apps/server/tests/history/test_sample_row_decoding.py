"""Low-level samples_v2 row encoding and decoding coverage."""

from __future__ import annotations

import dataclasses
import json
import math
from dataclasses import fields

import numpy as np
import pytest
from test_support.analysis import peaks_by_sample
from test_support.sensor_frames import sensor_frame_from_mapping

from vibesensor.domain.strength_metrics import StrengthPeak
from vibesensor.history.sample_store import (
    _V2_COLUMNS,
    sample_to_v2_row,
    selection_columns_from_rows,
    v2_peak_rows_to_sample_peaks,
    v2_rows_to_sensor_frames,
)
from vibesensor.recording.sensor_frame import SensorFrame


def _frame() -> SensorFrame:
    return sensor_frame_from_mapping(
        {
            "run_id": "run-1",
            "timestamp_utc": "2026-01-01T00:00:00Z",
            "t_s": 1.25,
            "analysis_window_start_us": 750000,
            "analysis_window_end_us": 1250000,
            "analysis_window_synced": True,
            "sensor_id": "sensor-1",
            "sensor_name": "Front left",
            "location": "front_left",
            "sample_rate_hz": 800,
            "speed_kmh": 42.5,
            "gps_speed_kmh": 43.0,
            "speed_source": "gps",
            "engine_rpm": 2100.0,
            "engine_rpm_source": "obd",
            "gear": 4.0,
            "final_drive_ratio": 3.55,
            "accel_x_g": 0.1,
            "accel_y_g": 0.2,
            "accel_z_g": 0.3,
            "dominant_freq_hz": 56.0,
            "dominant_axis": "x",
            "top_peaks": [{"hz": 56.0, "amp_g": 0.42}],
            "vibration_strength_db": 12.3,
            "strength_bucket": "moderate",
            "strength_peak_amp_g": 0.42,
            "strength_floor_amp_g": 0.02,
            "frames_dropped_total": 5,
            "queue_overflow_drops": 2,
        }
    )


def _row(row_id: int, **overrides: object) -> tuple[object, ...]:
    """A stored row of ``_frame()`` with some columns replaced by raw stored values."""
    frame = _frame()
    row = [row_id, *sample_to_v2_row(frame.run_id, frame)]
    for column, value in overrides.items():
        row[1 + _V2_COLUMNS.index(column)] = value
    return tuple(row)


_SENSOR_NAME_COLUMN = "client_name"  # the sensor's name keeps its stored column "client_name"
_PEAKS_JSON = (
    '[{"hz":56.0,"amp":0.42,"vibration_strength_db":12.3,"strength_bucket":"l2",'
    '"local_floor_amp_g":0.01},{"hz":0.0,"amp":0.5},{"hz":20,"amp":0.1}]'
)
_CANONICAL_ROWS = [
    _row(1),
    _row(2, top_peaks=None, speed_kmh=None, analysis_window_synced=0, strength_bucket=None),
    _row(3, top_peaks=_PEAKS_JSON, accel_x_g=float("inf"), gear=None),
    _row(4, top_peaks=json.dumps([{"hz": float(i + 1), "amp": 0.1} for i in range(12)])),
    _row(5, top_peaks="[]", frames_dropped_total=None, **{_SENSOR_NAME_COLUMN: None}),
]


def _stored_frame(**changes: object) -> SensorFrame:
    return dataclasses.replace(_frame(), **changes)


_TWELVE_PEAKS = tuple(StrengthPeak(float(i + 1), 0.1) for i in range(12))
_CANONICAL_FRAMES = [
    _frame(),
    _stored_frame(top_peaks=(), speed_kmh=None, analysis_window_synced=False, strength_bucket=None),
    _stored_frame(
        top_peaks=(StrengthPeak(56.0, 0.42, 12.3, "l2", 0.01), StrengthPeak(20.0, 0.1)),
        accel_x_g=None,
        gear=None,
    ),
    _stored_frame(top_peaks=_TWELVE_PEAKS[:10]),
    _stored_frame(top_peaks=(), frames_dropped_total=0, sensor_name=""),
]


def _field_types(frame: SensorFrame) -> list[type]:
    return [type(getattr(frame, field.name)) for field in fields(SensorFrame)]


def _peaks(*peaks: StrengthPeak) -> dict[str, object]:
    return {"top_peaks": peaks}


# A stored value of another kind than its column's, and what is read of it (None: a corrupt row).
_UNUSUAL_ROWS = [
    pytest.param({"speed_kmh": 80}, {"speed_kmh": 80.0}, id="integer-in-float-column"),
    pytest.param({"speed_kmh": "80.5"}, {"speed_kmh": 80.5}, id="text-number"),
    pytest.param({"sample_rate_hz": 800.0}, {"sample_rate_hz": 800}, id="float-in-integer-column"),
    pytest.param(
        {"top_peaks": '[{"hz":"56","amp":0.4}]'},
        _peaks(StrengthPeak(56.0, 0.4)),
        id="text-peak-number",
    ),
    pytest.param({"top_peaks": '[{"hz":56.0,"amp":null}]'}, _peaks(), id="null-peak-amp"),
    pytest.param({"top_peaks": '[{"hz":56.0,"amp":NaN}]'}, _peaks(), id="nan-token"),
    pytest.param(
        {"top_peaks": '[{"hz":56.0,"amp":0.4,"strength_bucket":" l2 "}]'},
        _peaks(StrengthPeak(56.0, 0.4, strength_bucket="l2")),
        id="untrimmed-bucket",
    ),
    pytest.param(
        {"top_peaks": '[{"hz":56.0,"amp":0.4,"local_floor_amp_g":"0.1"}]'},
        _peaks(StrengthPeak(56.0, 0.4, local_floor_amp_g=0.1)),
        id="text-local-floor",
    ),
    pytest.param(
        {"top_peaks": '[42, {"hz":56.0,"amp":0.4}]'},
        _peaks(StrengthPeak(56.0, 0.4)),
        id="non-object-peak",
    ),
    pytest.param({"sample_rate_hz": "fast"}, None, id="text-in-integer-column"),
    pytest.param({"sample_rate_hz": 800.5}, None, id="fraction-in-integer-column"),
    pytest.param({"top_peaks": "{not json"}, None, id="invalid-peak-json"),
    pytest.param({"top_peaks": '{"hz":56.0}'}, None, id="peak-object-not-list"),
]


@pytest.mark.parametrize(("stored", "read"), _UNUSUAL_ROWS)
def test_v2_rows_to_sensor_frames_reads_unusual_values_and_skips_corrupt_rows(
    stored: dict[str, object], read: dict[str, object] | None
) -> None:
    frames, skipped = v2_rows_to_sensor_frames([*_CANONICAL_ROWS, _row(6, **stored)])

    expected = [*_CANONICAL_FRAMES, *([] if read is None else [_stored_frame(**read)])]
    assert skipped == ([6] if read is None else [])
    assert frames == expected
    assert [_field_types(frame) for frame in frames] == [_field_types(f) for f in expected]


@pytest.mark.parametrize(("stored", "read"), _UNUSUAL_ROWS)
def test_v2_peak_rows_to_sample_peaks_reads_the_peaks_of_every_row(
    stored: dict[str, object], read: dict[str, object] | None
) -> None:
    rows = [*_CANONICAL_ROWS, _row(6, **stored)]

    peaks = v2_peak_rows_to_sample_peaks([(row[0], row[-1]) for row in rows])

    # A row whose peaks do not decode keeps its place, without peaks.
    last = () if "top_peaks" in stored and read is None else _stored_frame(**(read or {})).top_peaks
    assert peaks_by_sample(peaks) == [
        [(peak.hz, peak.amp, peak.local_floor_amp_g) for peak in top_peaks]
        for top_peaks in [*(frame.top_peaks for frame in _CANONICAL_FRAMES), last]
    ]


def _selection_rows(rows: list[tuple[object, ...]]) -> list[tuple[object, ...]]:
    columns = ("t_s", "vibration_strength_db", "strength_peak_amp_g", "top_peaks")
    return [(row[0], *(row[1 + _V2_COLUMNS.index(column)] for column in columns)) for row in rows]


@pytest.mark.parametrize(
    ("extra_row", "extra_values"),
    [
        pytest.param(_row(6, t_s=3), (6, 3.0, 12.3, 0.42, math.nan), id="integer-time"),
        pytest.param(
            _row(6, top_peaks='[{"hz":"56","amp":0.9}]'),
            (6, 1.25, 12.3, 0.42, 0.9),
            id="text-peak-number",
        ),
        pytest.param(_row(6, vibration_strength_db="loud"), None, id="text-strength"),
        pytest.param(_row(6, top_peaks="[oops"), None, id="invalid-peak-json"),
    ],
)
def test_selection_columns_from_rows_skips_only_corrupt_rows(
    extra_row: tuple[object, ...], extra_values: tuple[float, ...] | None
) -> None:
    columns, skipped = selection_columns_from_rows(_selection_rows([*_CANONICAL_ROWS, extra_row]))

    # The highest amplitude of the kept peaks, NaN without one.
    top_peak_amps = [math.nan, math.nan, 0.42, 0.1, math.nan]
    expected = [
        *((i + 1, 1.25, 12.3, 0.42, amp) for i, amp in enumerate(top_peak_amps)),
        *([] if extra_values is None else [extra_values]),
    ]
    assert skipped == int(extra_values is None)
    np.testing.assert_array_equal(
        np.column_stack([getattr(columns, field.name) for field in fields(columns)]), expected
    )
    assert columns.row_id.dtype == np.int64
