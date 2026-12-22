"""The live rotational speeds: which speed they rest on, and what blanks a family."""

from __future__ import annotations

import pytest
from test_support.core import TEST_CAR_ASPECTS

from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.live.rotational_speeds import (
    build_rotational_speeds_payload,
    rotational_basis_speed_source,
)
from vibesensor.speed.speed_source_config import ResolvedSpeedSource


@pytest.mark.parametrize(
    ("selected", "gps_enabled", "resolved", "expected"),
    [
        (SpeedSourceKind.GPS, True, "fallback_manual", "fallback_manual"),
        (SpeedSourceKind.OBD2, True, "fallback_manual", "fallback_manual"),
        (SpeedSourceKind.GPS, True, "none", "gps"),
        (SpeedSourceKind.GPS, False, "none", "unknown"),
        (SpeedSourceKind.MANUAL, False, "manual", "manual"),
        (SpeedSourceKind.OBD2, False, "none", "obd2"),
    ],
)
def test_the_speed_source_the_rotational_speeds_rest_on(
    selected: SpeedSourceKind, gps_enabled: bool, resolved: ResolvedSpeedSource, expected: str
) -> None:
    basis = rotational_basis_speed_source(
        selected, gps_enabled=gps_enabled, resolution_source=resolved
    )
    assert basis == expected


def test_build_rotational_speeds_payload_uses_measured_obd_engine_rpm() -> None:
    payload = build_rotational_speeds_payload(
        basis_speed_source="obd2",
        speed_mps=15.0,
        measured_engine_rpm=2450.0,
        analysis_settings=AnalysisSettingsSnapshot(**TEST_CAR_ASPECTS),
    )

    assert payload["wheel"]["mode"] == "calculated"
    assert payload["engine"]["mode"] == "measured"
    assert payload["engine"]["rpm"] == pytest.approx(2450.0)


def test_build_rotational_speeds_payload_blanks_only_the_family_missing_a_reference() -> None:
    tire_only = {
        key: value
        for key, value in TEST_CAR_ASPECTS.items()
        if key not in {"final_drive_ratio", "current_gear_ratio"}
    }
    payload = build_rotational_speeds_payload(
        basis_speed_source="gps",
        speed_mps=15.0,
        analysis_settings=AnalysisSettingsSnapshot(**tire_only),
    )

    assert payload["wheel"]["rpm"] is not None
    assert payload["driveshaft"] == {
        "rpm": None,
        "mode": "calculated",
        "reason": "missing_final_drive",
    }
    assert payload["engine"]["reason"] == "missing_final_drive"
    assert [band["key"] for band in payload["order_bands"] or []] == ["wheel_1x", "wheel_2x"]


@pytest.mark.parametrize(
    ("dropped", "speed_mps", "reasons"),
    [
        pytest.param(
            {"current_gear_ratio"},
            15.0,
            (None, None, "missing_gear_ratio"),
            id="no-top-gear",
        ),
        pytest.param(
            {"tire_width_mm"},
            15.0,
            ("missing_tire", "missing_tire", "missing_tire"),
            id="no-tire",
        ),
        pytest.param(
            {"current_gear_ratio"},
            None,
            ("speed_unavailable", "speed_unavailable", "missing_gear_ratio"),
            id="no-speed-names-the-missing-reference-first",
        ),
    ],
)
def test_a_blank_family_names_the_reference_it_needs(
    dropped: set[str],
    speed_mps: float | None,
    reasons: tuple[str | None, str | None, str | None],
) -> None:
    aspects = {key: value for key, value in TEST_CAR_ASPECTS.items() if key not in dropped}
    payload = build_rotational_speeds_payload(
        basis_speed_source="gps",
        speed_mps=speed_mps,
        analysis_settings=AnalysisSettingsSnapshot(**aspects),
    )

    assert (
        payload["wheel"]["reason"],
        payload["driveshaft"]["reason"],
        payload["engine"]["reason"],
    ) == reasons
