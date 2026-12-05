"""Two wheel corners hearing one wheel order: one finding per corner.

A second corner within twice the leader's level gets its own, weaker finding;
a near tie names both corners in one finding and neither again on its own.
"""

from __future__ import annotations

from typing import Any

import pytest
from test_support.analysis import run_analysis
from test_support.synthetic_samples import make_fault_samples

_SENSORS = ["front-left", "front-right", "rear-left", "rear-right"]


def _two_corner_summary(front_right_amp: float) -> dict[str, Any]:
    """Front-left hears the wheel order at 0.06 g, front-right at *front_right_amp*."""
    rows: list[dict[str, Any]] = []
    for index, speed in enumerate([50, 60, 70, 80, 90, 100]):
        rows += make_fault_samples(
            fault_sensor="front-left",
            sensors=_SENSORS,
            speed_kmh=speed,
            n_samples=12,
            start_t_s=index * 12.0,
            fault_amp=0.06,
            additional_faults=[
                {"sensor": "front-right", "amp": front_right_amp, "vibration_strength_db": 24.0}
            ],
        )
    return run_analysis(rows)


def _wheel_1x(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [finding for finding in findings if finding["finding_key"] == "wheel_1x"]


def test_a_second_corner_within_twice_the_level_gets_its_own_weaker_finding() -> None:
    t1 = _wheel_1x(_two_corner_summary(0.04)["findings"])

    assert [finding["strongest_location"] for finding in t1] == [
        "Front Left Wheel",
        "Front Right Wheel",
    ]
    # The second corner's confidence is the leader's over the dominance ratio (1.5).
    assert t1[1]["confidence"] == pytest.approx(t1[0]["confidence"] / 1.5)


def test_a_near_tie_names_each_corner_once() -> None:
    summary = _two_corner_summary(0.058)

    t1 = _wheel_1x(summary["findings"])
    # One finding naming both corners; neither corner gets a copy of its own.
    assert [finding["strongest_location"] for finding in t1] == [
        "ambiguous location: Front Left Wheel / Front Right Wheel",
    ]
    assert t1[0]["location_hotspot"]["ambiguous_locations"] == [
        "Front Left Wheel",
        "Front Right Wheel",
    ]
    assert [finding["strongest_location"] for finding in _wheel_1x(summary["top_causes"])] == [
        "ambiguous location: Front Left Wheel / Front Right Wheel",
    ]
