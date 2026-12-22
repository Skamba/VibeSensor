"""The analysis-settings and run-context snapshots."""

from __future__ import annotations

import pytest

from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.car import CarSnapshot
from vibesensor.domain.order_reference import order_reference_spec_from_snapshot
from vibesensor.domain.run_context import RunContextSnapshot
from vibesensor.settings.analysis_settings_codec import (
    analysis_settings_snapshot_from_mapping,
)


@pytest.mark.parametrize(
    ("factory", "extract", "expected"),
    [
        pytest.param(
            lambda: analysis_settings_snapshot_from_mapping({}),
            lambda snap: {
                "tire_width_mm": snap.tire_width_mm,
                "rim_in": snap.rim_in,
                "tire_deflection_factor": snap.tire_deflection_factor,
                "has_order_reference": order_reference_spec_from_snapshot(snap) is not None,
            },
            {
                "tire_width_mm": 0.0,
                "rim_in": 0.0,
                "tire_deflection_factor": 1.0,
                "has_order_reference": False,
            },
            id="analysis-settings-empty",
        ),
        pytest.param(
            lambda: RunContextSnapshot(),
            lambda ctx: {
                "car": ctx.car,
                "has_car_context": ctx.has_car_context,
                "active_car_id": ctx.active_car_id,
                "car_name": ctx.car_name,
                "car_type": ctx.car_type,
                "has_order_reference": order_reference_spec_from_snapshot(ctx.analysis_settings)
                is not None,
            },
            {
                "car": None,
                "has_car_context": False,
                "active_car_id": None,
                "car_name": None,
                "car_type": None,
                "has_order_reference": False,
            },
            id="run-context-empty",
        ),
    ],
)
def test_snapshot_codecs_accept_empty_input(factory, extract, expected) -> None:
    assert extract(factory()) == expected


class TestAnalysisSettingsSnapshotFromDict:
    """Boundary snapshot codec tests."""

    def test_mixed_invalid_payload_blocks_order_reference_projection(self) -> None:
        snap = analysis_settings_snapshot_from_mapping(
            {
                "tire_width_mm": "bad",
                "tire_aspect_pct": 55.0,
                "rim_in": 16.0,
                "current_gear_ratio": "0.82",
                "tire_deflection_factor": None,
            }
        )

        assert snap.tire_width_mm == 0.0
        assert snap.tire_aspect_pct == 55.0
        assert snap.rim_in == 16.0
        assert snap.current_gear_ratio == 0.82
        assert snap.tire_deflection_factor == 1.0
        assert order_reference_spec_from_snapshot(snap) is None

    def test_combined_fields_project_a_complete_order_reference_spec(self) -> None:
        snap = analysis_settings_snapshot_from_mapping(
            {
                "tire_width_mm": 285.0,
                "tire_aspect_pct": 30.0,
                "rim_in": 21.0,
                "final_drive_ratio": 3.08,
                "current_gear_ratio": 0.64,
                "speed_uncertainty_pct": 0.05,
                "tire_diameter_uncertainty_pct": 0.02,
                "final_drive_uncertainty_pct": 0.01,
                "gear_uncertainty_pct": 0.01,
                "tire_deflection_factor": 0.96,
            }
        )

        spec = order_reference_spec_from_snapshot(snap)

        assert spec is not None
        assert spec.tire_spec is not None
        assert spec.tire_spec.width_mm == 285.0
        assert spec.tire_spec.deflection_factor == 0.96
        assert spec.final_drive_ratio == pytest.approx(3.08)
        assert spec.current_gear_ratio == pytest.approx(0.64)
        assert spec.has_engine_reference is True
        assert spec.supports_engine_reference is True
        assert spec.tire_circumference_m > 0

    @pytest.mark.parametrize(
        ("payload", "field"),
        [
            pytest.param({"tire_width_mm": "not_a_number"}, "tire_width_mm", id="non-numeric"),
            pytest.param({"rim_in": None}, "rim_in", id="none"),
            pytest.param({"tire_width_mm": float("inf")}, "tire_width_mm", id="infinity"),
        ],
    )
    def test_invalid_scalar_values_default_to_zero(
        self,
        payload: dict[str, object],
        field: str,
    ) -> None:
        snap = analysis_settings_snapshot_from_mapping(payload)
        assert getattr(snap, field) == 0.0


class TestAnalysisSettingsOrderRef:
    """Order-reference projection helpers."""

    def test_missing_tire_returns_none(self) -> None:
        snap = AnalysisSettingsSnapshot()
        assert order_reference_spec_from_snapshot(snap) is None

    def test_valid_tire_returns_spec(self) -> None:
        snap = analysis_settings_snapshot_from_mapping(
            {"tire_width_mm": 285.0, "tire_aspect_pct": 30.0, "rim_in": 21.0}
        )
        spec = order_reference_spec_from_snapshot(snap)
        assert spec is not None
        assert spec.tire_spec is not None
        assert spec.tire_spec.width_mm == 285.0

    def test_snapshot_projection_preserves_engine_reference_inputs(self) -> None:
        snap = AnalysisSettingsSnapshot(
            tire_width_mm=285.0,
            tire_aspect_pct=30.0,
            rim_in=21.0,
            final_drive_ratio=3.08,
            current_gear_ratio=0.64,
            tire_deflection_factor=0.97,
        )

        spec = order_reference_spec_from_snapshot(snap)

        assert spec is not None
        assert spec.final_drive_ratio == pytest.approx(3.08)
        assert spec.current_gear_ratio == pytest.approx(0.64)
        assert spec.tire_spec is not None
        assert spec.tire_spec.deflection_factor == pytest.approx(0.97)
        assert spec.has_engine_reference is True


# ── RunContextSnapshot ──────────────────────────────────────────────


class TestRunContextSnapshot:
    """Typed domain tests for RunContextSnapshot."""

    def test_convenience_accessors_delegate_to_car_snapshot(self) -> None:
        ctx = RunContextSnapshot(
            analysis_settings=AnalysisSettingsSnapshot(),
            car=CarSnapshot(
                car_id="car-1",
                name="Primary",
                car_type="sedan",
                variant="track",
            ),
        )

        assert ctx.has_car_context is True
        assert ctx.active_car_id == "car-1"
        assert ctx.car_name == "Primary"
        assert ctx.car_type == "sedan"
        assert ctx.car is not None
        assert ctx.car.variant == "track"

    def test_partial_car_context_stays_usable_without_fake_analysis_defaults(self) -> None:
        ctx = RunContextSnapshot(
            car=CarSnapshot(
                car_id=None,
                name="Project Car",
                car_type=None,
                variant="prototype",
            ),
        )

        assert ctx.has_car_context is True
        assert ctx.active_car_id is None
        assert ctx.car_name == "Project Car"
        assert ctx.car_type is None
        assert ctx.car is not None
        assert ctx.car.variant == "prototype"
        assert order_reference_spec_from_snapshot(ctx.analysis_settings) is None
