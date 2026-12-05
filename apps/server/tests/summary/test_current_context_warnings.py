"""The current-context warning History adds when the car's settings changed since the run."""

from __future__ import annotations

import pytest

from vibesensor.domain.car import CarSnapshot
from vibesensor.recording.run_metadata import run_metadata_from_mapping
from vibesensor.summary.run_context_warning import (
    WARNING_CODE_CAR_SETTINGS_CHANGED,
    WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
    RunContextWarning,
    add_current_context_warnings,
)

_STORED_WARNING = RunContextWarning(
    code=WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
    severity="warn",
    applies_to="order_analysis",
    title={"_i18n_key": "RUN_CONTEXT_WARNING_REFERENCE_INCOMPLETE_TITLE"},
    detail={"_i18n_key": "RUN_CONTEXT_WARNING_REFERENCE_INCOMPLETE_DETAIL"},
)


@pytest.mark.parametrize(
    ("stored", "expected_codes"),
    [
        pytest.param(
            [_STORED_WARNING],
            [WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE, WARNING_CODE_CAR_SETTINGS_CHANGED],
            id="appended-to-stored-warnings",
        ),
        pytest.param(None, [WARNING_CODE_CAR_SETTINGS_CHANGED], id="no-stored-warnings"),
    ],
)
def test_a_car_changed_since_the_run_adds_a_settings_changed_warning(
    stored: list[RunContextWarning] | None, expected_codes: list[str]
) -> None:
    metadata = run_metadata_from_mapping(
        {
            "run_id": "run-1",
            "raw_sample_rate_hz": 800,
            "analysis_settings_snapshot": {
                "tire_width_mm": 245.0,
                "tire_aspect_pct": 40.0,
                "rim_in": 19.0,
            },
            "active_car_snapshot": {
                "id": "car-a",
                "name": "Track Car",
                "type": "coupe",
            },
        },
    )

    warnings = add_current_context_warnings(
        stored,
        metadata=metadata,
        current_active_car_snapshot=CarSnapshot(
            car_id="car-b",
            name="Daily Car",
            car_type="wagon",
            aspects={"tire_width_mm": 225.0, "tire_aspect_pct": 45.0, "rim_in": 18.0},
        ),
    )

    assert [warning.code for warning in warnings] == expected_codes
    assert all(isinstance(warning, RunContextWarning) for warning in warnings)
    if stored:
        assert warnings[0] == _STORED_WARNING
