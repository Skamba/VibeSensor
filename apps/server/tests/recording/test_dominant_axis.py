"""Which axis is recorded as a sample's dominant one."""

from __future__ import annotations

import pytest
from test_support.synthetic_samples import axis_spectrum

from vibesensor.live.payload_types import SensorMetrics
from vibesensor.recording.dominant_axis import dominant_axis


@pytest.mark.parametrize(
    ("x_peak", "y_peak", "dominant_hz", "expected"),
    [
        pytest.param((42.0, 0.3), (42.0, 0.1), None, "", id="no-dominant-frequency"),
        pytest.param((42.0, 0.3), (42.0, 0.1), 42.0, "x", id="clear"),
        pytest.param((42.0, 0.2), (42.0, 0.3), 42.0, "y", id="clear-other-axis"),
        pytest.param((42.0, 0.2), (42.0, 0.2), 42.0, "combined", id="tie"),
        pytest.param((20.0, 0.1), (60.0, 0.1), 42.0, "", id="no-peak-near-the-frequency"),
    ],
)
def test_the_dominant_axis(
    x_peak: tuple[float, float],
    y_peak: tuple[float, float],
    dominant_hz: float | None,
    expected: str,
) -> None:
    metrics: SensorMetrics = {
        "x": axis_spectrum(x_peak),
        "y": axis_spectrum(y_peak),
        "z": axis_spectrum(),
    }

    assert dominant_axis(metrics, dominant_hz) == expected
