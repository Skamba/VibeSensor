"""The sample records built from the live sensors' metrics."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import create_autospec

import pytest
from test_support.synthetic_samples import axis_spectrum

from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.live.analysis_time_range import AnalysisTimeRange
from vibesensor.live.processor import SignalProcessor
from vibesensor.recording.sample_builder import build_sample_records
from vibesensor.recording.sensor_frame import SensorFrame
from vibesensor.recording.sensor_frame_fields import sensor_frame_to_json_object
from vibesensor.speed.speed_resolution import AlignedSpeedContext

_RUN_START_S = 100.0


def _window(start_s: float, end_s: float, *, synced: bool = True) -> AnalysisTimeRange:
    return AnalysisTimeRange(
        start_s=start_s, end_s=end_s, synced=synced, centre_s=(start_s + end_s) / 2
    )


def _build(
    *sensor_ids: str,
    metrics: dict[str, Any] | None = None,
    windows: dict[str, AnalysisTimeRange] | None = None,
    speeds: dict[float | None, AlignedSpeedContext] | None = None,
) -> list[SensorFrame]:
    """The records of the given sensors, 1.25 s into a run."""
    registry = create_autospec(SensorRegistry, instance=True)
    registry.active_sensor_ids.return_value = list(sensor_ids)
    registry.get.side_effect = lambda sensor_id: SimpleNamespace(
        sensor_id=sensor_id,
        sample_rate_hz=400,
        frames_dropped=3,
        queue_overflow_drops=5,
        expected_queue_overflow_drops=2,
    )
    processor = create_autospec(SignalProcessor, instance=True)
    processor.sensors_with_recent_data.side_effect = lambda ids, max_age_s: ids
    processor.latest_metrics.return_value = metrics or {"combined": {"strength_metrics": {}}}
    processor.latest_sample_xyz.return_value = (0.1, 0.2, 0.3)
    processor.latest_sample_rate_hz.return_value = 416
    processor.latest_analysis_time_range.side_effect = (windows or {}).get
    no_speed = AlignedSpeedContext("gps", None, None)
    return build_sample_records(
        run_id="r1",
        t_s=1.25,
        timestamp_utc="2026-01-01T00:00:00Z",
        run_start_mono_s=_RUN_START_S,
        registry=registry,
        processor=processor,
        speed_provider=SimpleNamespace(  # type: ignore[arg-type]
            speed_context_at=lambda target_s: (speeds or {}).get(target_s, no_speed)
        ),
        analysis_settings_snapshot=AnalysisSettingsSnapshot(),
        default_sample_rate_hz=800,
        sensor_presentation=lambda record, *, sample_rate_hz: (
            f"{record.sensor_id} at {sample_rate_hz}",
            "front_left_wheel",
        ),
    )


def _strength_metrics(*top_peaks: dict[str, object]) -> dict[str, Any]:
    return {
        "strength_metrics": {
            "vibration_strength_db": 22.0,
            "strength_bucket": "l2",
            "peak_amp_g": 0.15,
            "noise_floor_amp_g": 0.003,
            "top_peaks": list(top_peaks),
        }
    }


_PEAK = {"hz": 15.0, "amp": 0.12, "vibration_strength_db": 22.0, "strength_bucket": "l2"}
_PEAK_AT_ZERO_HZ = {"hz": 0.0, "amp": 0.99, "vibration_strength_db": 99.0, "strength_bucket": "l5"}


def test_no_active_sensors() -> None:
    assert _build() == []


def test_a_record_holds_the_sensor_its_strength_and_its_window() -> None:
    (frame,) = _build(
        "sensor-1",
        metrics={"combined": _strength_metrics(_PEAK, _PEAK_AT_ZERO_HZ)},
        windows={"sensor-1": _window(100.5, 101.0)},
    )

    assert (frame.sensor_name, frame.location) == ("sensor-1 at 416", "front_left_wheel")
    assert (frame.accel_x_g, frame.accel_y_g, frame.accel_z_g) == (0.1, 0.2, 0.3)
    assert frame.dominant_freq_hz == 15.0
    assert frame.dominant_axis == ""
    assert frame.vibration_strength_db == 22.0
    assert frame.strength_peak_amp_g == 0.15
    assert frame.strength_floor_amp_g == 0.003
    assert frame.strength_bucket == "l2"
    assert frame.analysis_window_start_us == 500_000
    assert frame.analysis_window_end_us == 1_000_000
    assert frame.analysis_window_synced is True
    assert frame.frames_dropped_total == 3
    # Without the drops that were expected.
    assert frame.queue_overflow_drops == 3
    assert sensor_frame_to_json_object(frame)["top_peaks"] == [_PEAK]


@pytest.mark.parametrize(
    ("y_amp_g", "axis"),
    [pytest.param(0.05, "x", id="clear"), pytest.param(0.12, "combined", id="ambiguous")],
)
def test_the_dominant_axis_follows_the_axis_peaks(y_amp_g: float, axis: str) -> None:
    (frame,) = _build(
        "sensor-1",
        metrics={
            "x": axis_spectrum((15.0, 0.12)),
            "y": axis_spectrum((15.0, y_amp_g)),
            "z": axis_spectrum(),
            "combined": _strength_metrics(_PEAK),
        },
    )

    assert frame.dominant_axis == axis


def test_each_sensor_gets_the_speed_of_its_own_window() -> None:
    first, second, third = _build(
        "sensor-a",
        "sensor-b",
        "sensor-c",
        windows={
            "sensor-a": _window(100.0, 101.0),
            "sensor-b": _window(102.0, 103.0),
            "sensor-c": _window(110.0, 111.0),
        },
        speeds={
            100.5: AlignedSpeedContext("gps", 10.0, 10.0),
            102.5: AlignedSpeedContext("gps", 25.0, 25.0),
        },
    )

    assert first.speed_kmh == pytest.approx(36.0)
    assert second.speed_kmh == pytest.approx(90.0)
    # Nothing was measured near the third window.
    assert (third.speed_kmh, third.speed_source) == (None, "gps_unaligned")
    assert (third.engine_rpm, third.engine_rpm_source) == (None, "context_unaligned")


def test_a_synced_window_from_before_the_recording_is_left_out() -> None:
    frames = _build(
        "early",
        "early-unsynced",
        windows={
            "early": _window(99.5, 100.5),
            "early-unsynced": _window(99.5, 100.5, synced=False),
        },
    )

    assert [frame.sensor_id for frame in frames] == ["early-unsynced"]
