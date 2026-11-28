"""The current-context warning History adds when the car's settings changed since the run."""

from __future__ import annotations

from vibesensor.domain.car import CarSnapshot
from vibesensor.recording.run_metadata import run_metadata_from_mapping
from vibesensor.summary.run_context_warning import (
    WARNING_CODE_CAR_SETTINGS_CHANGED,
    WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
    RunContextWarning,
    add_current_context_warnings,
)


class TestCurrentContextWarnings:
    def test_returns_app_level_models(self) -> None:
        warnings = add_current_context_warnings(
            [
                RunContextWarning(
                    code=WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
                    severity="warn",
                    applies_to="order_analysis",
                    title={"_i18n_key": "RUN_CONTEXT_WARNING_REFERENCE_INCOMPLETE_TITLE"},
                    detail={"_i18n_key": "RUN_CONTEXT_WARNING_REFERENCE_INCOMPLETE_DETAIL"},
                )
            ],
            metadata=run_metadata_from_mapping(
                {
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
                }
            ),
            current_active_car_snapshot=CarSnapshot(
                car_id="car-b",
                name="Daily Car",
                car_type="wagon",
                aspects={"tire_width_mm": 225.0, "tire_aspect_pct": 45.0, "rim_in": 18.0},
            ),
        )

        assert [warning.code for warning in warnings] == [
            WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
            WARNING_CODE_CAR_SETTINGS_CHANGED,
        ]
        assert all(isinstance(warning, RunContextWarning) for warning in warnings)

    def test_supports_typed_metadata_without_boundary_reprojection(self) -> None:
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
            None,
            metadata=metadata,
            current_active_car_snapshot=CarSnapshot(
                car_id="car-b",
                name="Daily Car",
                car_type="wagon",
                aspects={"tire_width_mm": 225.0, "tire_aspect_pct": 45.0, "rim_in": 18.0},
            ),
        )

        assert [warning.code for warning in warnings] == [WARNING_CODE_CAR_SETTINGS_CHANGED]
