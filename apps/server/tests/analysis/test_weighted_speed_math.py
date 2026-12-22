"""Amplitude-weighted speed helpers ignore empty, weightless and standing-still inputs."""

from __future__ import annotations

from vibesensor.analysis.math_utils import weighted_percentile
from vibesensor.analysis.speed_profile_helpers import strongest_speed_band


def test_weighted_percentile_of_nothing_is_none() -> None:
    assert weighted_percentile([], 0.5) is None
    assert weighted_percentile([(10.0, 0.0), (20.0, 0.0)], 0.5) is None


def test_the_strongest_band_ignores_standing_still() -> None:
    assert strongest_speed_band([(0.0, 0.9), (80.0, 0.08)]) == "80-90 km/h"
    assert strongest_speed_band([(0.0, 0.9)]) is None


def test_the_strongest_band_needs_enough_points_to_say_how_hard_it_shakes() -> None:
    # Two loud points at 80-90 km/h against six quieter ones at 60-70 km/h.
    points = [(85.0, 0.9), (86.0, 0.9), *((62.0 + 0.5 * i, 0.3) for i in range(6))]

    assert strongest_speed_band(points) == "60-70 km/h"
    # With no band reaching three points, the loudest one names it.
    assert strongest_speed_band(points[:4]) == "80-90 km/h"
