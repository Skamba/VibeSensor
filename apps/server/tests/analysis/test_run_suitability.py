"""The stored suitability checks, and the frame and saturation counts behind them."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from vibesensor.analysis.run_suitability import (
    counter_increase,
    run_suitability_checks,
    with_incomplete_raw_replay,
)
from vibesensor.report.i18n import tr
from vibesensor.report.run_quality import suitability_check_detail
from vibesensor.summary.contracts import RunSuitabilityCheck

_GOOD_RUN: dict[str, Any] = {
    "steady_speed": False,
    "speed_sufficient": True,
    "manual_speed": False,
    "sensor_count": 3,
    "reference_complete": True,
    "saturated_samples": 0,
    "dropped_frames": 0,
    "overflow_drops": 0,
    "loose_mounts": 0,
}


def _checks(**changed: Any) -> dict[str, RunSuitabilityCheck]:
    checks = run_suitability_checks(**{**_GOOD_RUN, **changed})
    return {check["check_key"].removeprefix("SUITABILITY_CHECK_"): check for check in checks}


def test_a_good_run_passes_every_check() -> None:
    assert {
        name: (check["state"], check["explanation"]) for name, check in _checks().items()
    } == {
        "SPEED_VARIATION": ("pass", {"_i18n_key": "SUITABILITY_SPEED_VARIATION_PASS"}),
        "SENSOR_COVERAGE": ("pass", {"_i18n_key": "SUITABILITY_SENSOR_COVERAGE_PASS"}),
        "REFERENCE_COMPLETENESS": (
            "pass",
            {"_i18n_key": "SUITABILITY_REFERENCE_COMPLETENESS_PASS"},
        ),
        "SATURATION_AND_OUTLIERS": ("pass", {"_i18n_key": "SUITABILITY_SATURATION_PASS"}),
        "FRAME_INTEGRITY": ("pass", {"_i18n_key": "SUITABILITY_FRAME_INTEGRITY_PASS"}),
    }


@pytest.mark.parametrize(
    ("changed", "name", "explanation"),
    [
        (
            {"speed_sufficient": False},
            "SPEED_VARIATION",
            {"_i18n_key": "SUITABILITY_SPEED_VARIATION_WARN"},
        ),
        (
            {"manual_speed": True, "steady_speed": True},
            "SPEED_VARIATION",
            {"_i18n_key": "SUITABILITY_SPEED_VARIATION_MANUAL", "manual_speed": 1},
        ),
        (
            {"steady_speed": True},
            "SPEED_VARIATION",
            {"_i18n_key": "SUITABILITY_SPEED_VARIATION_STEADY", "steady_speed": 1},
        ),
        (
            {"sensor_count": 2},
            "SENSOR_COVERAGE",
            {"_i18n_key": "SUITABILITY_SENSOR_COVERAGE_WARN"},
        ),
        (
            {"reference_complete": False},
            "REFERENCE_COMPLETENESS",
            {"_i18n_key": "SUITABILITY_REFERENCE_COMPLETENESS_WARN"},
        ),
        (
            {"saturated_samples": 3},
            "SATURATION_AND_OUTLIERS",
            {"_i18n_key": "SUITABILITY_SATURATION_WARN", "sat_count": 3},
        ),
        (
            {"dropped_frames": 5, "overflow_drops": 1},
            "FRAME_INTEGRITY",
            {
                "_i18n_key": "SUITABILITY_FRAME_INTEGRITY_WARN",
                "total_dropped": 5,
                "total_overflow": 1,
            },
        ),
        (
            {"loose_mounts": 2},
            "SENSOR_MOUNTS",
            {"_i18n_key": "SUITABILITY_SENSOR_MOUNTS_WARN", "loose_sensors": 2},
        ),
    ],
)
def test_a_shortcoming_warns_in_its_own_check_only(
    changed: dict[str, Any], name: str, explanation: dict[str, object]
) -> None:
    checks = _checks(**changed)

    assert (checks[name]["state"], checks[name]["explanation"]) == ("warn", explanation)
    assert [other for other, check in checks.items() if check["state"] != "pass"] == [name]


@pytest.mark.parametrize(
    ("dropped_frames", "expected_key"),
    [
        (0, "SUITABILITY_FRAME_INTEGRITY_REPLAY_WARN"),
        (4, "SUITABILITY_FRAME_INTEGRITY_WARN"),
    ],
)
def test_an_incomplete_raw_replay_fails_frame_integrity(
    dropped_frames: int, expected_key: str
) -> None:
    before = run_suitability_checks(**{**_GOOD_RUN, "dropped_frames": dropped_frames})
    after = with_incomplete_raw_replay(before, partial=34, missing=0, gaps=2, overlaps=2)

    assert after[:4] == before[:4]
    assert after[4]["state"] == "warn"
    explanation = after[4]["explanation"]
    assert isinstance(explanation, dict)
    assert (explanation["_i18n_key"], explanation["total_dropped"]) == (
        expected_key,
        dropped_frames,
    )


def test_the_report_words_a_loose_mount() -> None:
    row = _checks(loose_mounts=2)["SENSOR_MOUNTS"]

    assert [tr(lang, row["check_key"]) for lang in ("en", "nl")] == [
        "Sensor mounting",
        "Sensorbevestiging",
    ]
    assert suitability_check_detail("en", row, speed_unit="kmh") == (
        "One or more sensors moved on their mount during the drive, so the vibration measured"
        " there is less reliable."
    )


@pytest.mark.parametrize(
    ("readings", "expected"),
    [
        pytest.param([], 0, id="empty"),
        pytest.param([5], 0, id="single-value"),
        pytest.param([0, 1, 3, 6], 6, id="monotonic-increase"),
        # A counter reset (a decrease) adds nothing: 5 + 0 + 5.
        pytest.param([0, 5, 2, 7], 10, id="reset-ignored"),
        pytest.param([3, 3, 3], 0, id="all-same-value"),
    ],
)
def test_counter_increase(readings: list[int], expected: int) -> None:
    assert counter_increase(np.array(readings, dtype=np.int64)) == expected
