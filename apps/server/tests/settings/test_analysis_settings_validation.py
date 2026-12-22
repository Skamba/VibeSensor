"""Analysis settings drop invalid values and keep the previous ones."""

from __future__ import annotations

from math import inf, nan

import pytest

from vibesensor.settings.analysis_settings import sanitize_analysis_settings
from vibesensor.settings.services import build_settings_services


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param({"tire_width_mm": -1.0, "rim_in": 0.0}, id="non-positive-required"),
        pytest.param({"speed_uncertainty_pct": -0.1}, id="negative-non-negative-field"),
        pytest.param({"unknown_field": 42.0}, id="unknown-key"),
        pytest.param({"tire_width_mm": nan, "rim_in": inf}, id="non-finite"),
    ],
)
def test_sanitize_drops_invalid_values(raw: dict[str, float]) -> None:
    assert sanitize_analysis_settings(raw) == {}


def test_active_car_aspect_updates_are_clamped_and_reject_negative_uncertainty() -> None:
    services = build_settings_services()
    created = services.car_settings.add_car({"name": "Bounds"})
    services.car_settings.set_active_car(created.cars[0]["id"])
    before = services.car_settings.analysis_settings_snapshot()

    services.car_settings.update_active_car_aspects(
        {"tire_width_mm": 900.0, "rim_in": 5.0, "speed_uncertainty_pct": -1.0}
    )

    after = services.car_settings.analysis_settings_snapshot()
    assert after.tire_width_mm == 500.0
    assert after.rim_in == 10.0
    assert after.speed_uncertainty_pct == before.speed_uncertainty_pct


def test_uncertainty_only_updates_keep_the_order_reference_status() -> None:
    services = build_settings_services()
    created = services.car_settings.add_car({"name": "Status"})
    services.car_settings.set_active_car(created.cars[0]["id"])
    services.car_settings.update_active_car_aspects({"tire_width_mm": 255.0})
    before = services.car_settings.get_cars().cars[0].get("order_reference_status")

    services.car_settings.update_active_car_aspects({"speed_uncertainty_pct": 2.0})

    assert before is not None
    assert services.car_settings.get_cars().cars[0].get("order_reference_status") == before
