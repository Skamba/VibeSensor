"""Speed context resolution: speed source, GPS speed and engine RPM."""

from __future__ import annotations

import pytest

from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.recording.sample_speed_context import SpeedContext, resolve_speed_context
from vibesensor.speed.speed_resolution import AlignedSpeedContext


def _analysis_settings_snapshot(
    *, current_gear_ratio: float | None = 1.0
) -> AnalysisSettingsSnapshot:
    payload: dict[str, float] = {
        "tire_width_mm": 205,
        "tire_aspect_pct": 55,
        "rim_in": 16,
        "final_drive_ratio": 3.73,
    }
    if current_gear_ratio is not None:
        payload["current_gear_ratio"] = current_gear_ratio
    return AnalysisSettingsSnapshot(**payload)


# 205/55 R16, no deflection: 0.6322 m diameter -> 1.986 m circumference.
# 36 km/h -> 5.034 wheel Hz x 3.73 final drive x 1.0 gear -> 1126.6 rpm.
_RPM_AT_36_KMH = pytest.approx(1126.6, rel=0.01)
_ESTIMATED = "estimated_from_speed_and_ratios"


@pytest.mark.parametrize(
    ("aligned", "gear_ratio", "expected"),
    [
        pytest.param(
            AlignedSpeedContext("gps", 10.0, 10.0),
            1.0,
            SpeedContext(36.0, 36.0, "gps", _RPM_AT_36_KMH, _ESTIMATED),
            id="gps",
        ),
        pytest.param(
            AlignedSpeedContext("manual", 10.0, 5.0),
            1.0,
            SpeedContext(36.0, 18.0, "manual", _RPM_AT_36_KMH, _ESTIMATED),
            id="manual-beside-gps",
        ),
        pytest.param(
            AlignedSpeedContext("obd2", 10.0, None, engine_rpm=3210.0),
            1.0,
            SpeedContext(36.0, None, "obd2", 3210.0, "obd2"),
            id="measured-rpm-wins-over-the-estimate",
        ),
        pytest.param(
            AlignedSpeedContext("gps", 10.0, 10.0),
            None,
            SpeedContext(36.0, 36.0, "gps", None, "missing"),
            id="unknown-gear",
        ),
        pytest.param(
            AlignedSpeedContext("gps", None, None),
            1.0,
            SpeedContext(None, None, "gps_unaligned", None, "context_unaligned"),
            id="no-speed-near-the-window",
        ),
    ],
)
def test_the_speed_values_stored_with_a_sample(
    aligned: AlignedSpeedContext, gear_ratio: float | None, expected: SpeedContext
) -> None:
    settings = _analysis_settings_snapshot(current_gear_ratio=gear_ratio)

    assert resolve_speed_context(aligned, settings) == expected
