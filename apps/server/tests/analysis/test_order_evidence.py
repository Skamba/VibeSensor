"""The speed a finding is stated at when its matches carry no speed of their own."""

from __future__ import annotations

import pytest

from vibesensor.analysis.diagnosis.order_evidence import reference_speed_kmh
from vibesensor.domain.finding import Finding


@pytest.mark.parametrize(
    ("band", "speed"),
    [
        pytest.param("60-70 km/h", 65.0, id="range"),
        # The location window of a steady drive (``weighted_speed_window_label``).
        pytest.param("50 km/h", 50.0, id="one-speed"),
        pytest.param("fast", None, id="not-a-speed"),
        pytest.param(None, None, id="none"),
    ],
)
def test_a_finding_without_speeds_is_stated_at_its_speed_band(
    band: str | None, speed: float | None
) -> None:
    assert reference_speed_kmh(Finding(strongest_speed_band=band)) == speed
