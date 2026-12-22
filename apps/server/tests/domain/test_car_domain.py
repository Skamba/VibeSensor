"""Tests for order-reference and car domain objects."""

from __future__ import annotations

import math
from typing import Any

import pytest

from vibesensor.domain.car import Car, CarSnapshot
from vibesensor.domain.drive_layout import Axle, final_drive_axle_for, has_propshaft
from vibesensor.domain.order_reference import order_reference_spec_from_mapping
from vibesensor.domain.vehicle_configuration import VehicleDrivetrain, VehicleFuelType


def _order_settings(**overrides: float) -> dict[str, float]:
    settings = {
        "tire_width_mm": 285.0,
        "tire_aspect_pct": 30.0,
        "rim_in": 21.0,
    }
    settings.update(overrides)
    return settings


# ---------------------------------------------------------------------------
# OrderReferenceSpec tests
# ---------------------------------------------------------------------------


class TestOrderReferenceSpecFromSettings:
    def test_returns_none_when_missing_tire_keys(self) -> None:
        assert order_reference_spec_from_mapping({"final_drive_ratio": 3.0}) is None

    def test_returns_spec_with_complete_tire_keys(self) -> None:
        settings = _order_settings(
            final_drive_ratio=3.08,
            current_gear_ratio=0.64,
            speed_uncertainty_pct=1.0,
            tire_diameter_uncertainty_pct=1.0,
            final_drive_uncertainty_pct=0.1,
            gear_uncertainty_pct=0.2,
            tire_deflection_factor=0.97,
        )
        spec = order_reference_spec_from_mapping(settings)
        assert spec is not None
        assert spec.tire_setup.boundary_tire_spec.width_mm == 285.0
        assert spec.final_drive_ratio == 3.08
        assert spec.current_gear_ratio == 0.64
        assert spec.tire_setup.boundary_tire_spec.deflection_factor == 0.97

    def test_missing_non_tire_keys_default_to_zero(self) -> None:
        settings = {"tire_width_mm": 205.0, "tire_aspect_pct": 55.0, "rim_in": 16.0}
        spec = order_reference_spec_from_mapping(settings)
        assert spec is not None
        assert spec.final_drive_ratio == 0.0
        assert spec.speed_uncertainty_pct == 0.0

    @pytest.mark.parametrize(
        ("deflection_factor", "effective_factor"),
        [
            pytest.param(0.97, 0.97, id="deflected"),
            pytest.param(1.5, 1.0, id="factor-above-one-ignored"),
        ],
    )
    def test_tire_circumference(self, deflection_factor: float, effective_factor: float) -> None:
        spec = order_reference_spec_from_mapping(
            _order_settings(tire_deflection_factor=deflection_factor)
        )
        assert spec is not None
        # 21" rim + 2 x 85.5 mm sidewall = 704.4 mm diameter
        assert spec.tire_circumference_m == pytest.approx(0.7044 * math.pi * effective_factor)

    def test_staggered_tire_setup_prefers_rear_axle_when_selected(self) -> None:
        spec = order_reference_spec_from_mapping(
            {
                "front_tire_width_mm": 245.0,
                "front_tire_aspect_pct": 40.0,
                "front_rim_in": 21.0,
                "rear_tire_width_mm": 275.0,
                "rear_tire_aspect_pct": 35.0,
                "rear_rim_in": 21.0,
                "default_axle_for_speed": "rear",
            }
        )
        assert spec is not None
        assert spec.tire_setup.is_staggered is True
        assert spec.tire_setup.boundary_tire_spec.width_mm == 275.0
        assert spec.tire_circumference_m == spec.tire_setup.rear.circumference_m

    def test_staggered_axles_turn_their_wheels_at_their_own_tires_rate(self) -> None:
        spec = order_reference_spec_from_mapping(
            {
                "front_tire_width_mm": 245.0,
                "front_tire_aspect_pct": 40.0,
                "front_rim_in": 21.0,
                "rear_tire_width_mm": 275.0,
                "rear_tire_aspect_pct": 35.0,
                "rear_rim_in": 21.0,
            }
        )
        assert spec is not None
        front = spec.wheel_hz_from_speed_kmh(100.0, "front")
        rear = spec.wheel_hz_from_speed_kmh(100.0, "rear")
        assert front is not None and rear is not None
        setup = spec.tire_setup
        assert front / rear == pytest.approx(
            setup.rear.circumference_m / setup.front.circumference_m
        )
        # No one axle (a sensor off the wheels): the speed reference's, the rear.
        assert spec.wheel_hz_from_speed_kmh(100.0) == rear

    def test_staggered_tire_setup_supports_average_effective_circumference(self) -> None:
        spec = order_reference_spec_from_mapping(
            {
                "front_tire_width_mm": 245.0,
                "front_tire_aspect_pct": 40.0,
                "front_rim_in": 21.0,
                "rear_tire_width_mm": 275.0,
                "rear_tire_aspect_pct": 35.0,
                "rear_rim_in": 21.0,
                "default_axle_for_speed": "average",
            }
        )
        assert spec is not None
        expected = (
            spec.tire_setup.front.circumference_m + spec.tire_setup.rear.circumference_m
        ) / 2.0
        assert spec.tire_circumference_m == expected

    @pytest.mark.parametrize(("gear_ratio", "expected"), [(0.64, True), (0.0, False)])
    def test_engine_reference_needs_a_gear_ratio(self, gear_ratio: float, expected: bool) -> None:
        spec = order_reference_spec_from_mapping(_order_settings(current_gear_ratio=gear_ratio))
        assert spec is not None
        assert spec.has_engine_reference is expected

    def test_driveshaft_reference_needs_final_drive(self) -> None:
        with_drive = order_reference_spec_from_mapping(_order_settings(final_drive_ratio=3.08))
        without_drive = order_reference_spec_from_mapping(_order_settings())
        assert with_drive is not None and without_drive is not None
        assert with_drive.supports_driveshaft_reference is True
        assert without_drive.supports_driveshaft_reference is False
        assert without_drive.supports_wheel_reference is True


def _car(**fields: Any) -> Car:
    return Car(id="car-1", name="Test", car_type="sedan", **fields)


def test_car_keeps_the_references_of_an_incomplete_tire_size_as_given() -> None:
    aspects = {"tire_width_mm": 285.0, "final_drive_ratio": 3.08}

    assert dict(_car(aspects=aspects).aspects) == aspects


_TUNING = {
    "speed_uncertainty_pct": 1.0,
    "tire_diameter_uncertainty_pct": 1.0,
    "final_drive_uncertainty_pct": 0.1,
    "gear_uncertainty_pct": 0.2,
    "tire_deflection_factor": 0.97,
}
_FRONT = {"front_tire_width_mm": 245.0, "front_tire_aspect_pct": 40.0, "front_rim_in": 21.0}
_REAR = {"rear_tire_width_mm": 275.0, "rear_tire_aspect_pct": 35.0, "rear_rim_in": 21.0}


def test_car_with_staggered_tires_has_the_speed_axles_size_as_its_one_size() -> None:
    car = _car(aspects={**_FRONT, **_REAR, "default_axle_for_speed": "rear", **_TUNING})

    assert dict(car.aspects) == {
        "tire_width_mm": 275.0,
        "tire_aspect_pct": 35.0,
        "rim_in": 21.0,
        **_FRONT,
        **_REAR,
        "default_axle_for_speed": "rear",
        **_TUNING,
    }


def test_car_with_the_same_tires_all_round_keeps_only_the_one_size() -> None:
    same_rear = {key.replace("front", "rear"): value for key, value in _FRONT.items()}
    car = _car(aspects={**_FRONT, **same_rear, "default_axle_for_speed": "rear", **_TUNING})

    assert dict(car.aspects) == {
        "tire_width_mm": 245.0,
        "tire_aspect_pct": 40.0,
        "rim_in": 21.0,
        **_TUNING,
    }


def test_car_snapshot_aspects_mapping_is_immutable() -> None:
    source_aspects = {"a": 1.0}
    snap = CarSnapshot(aspects=source_aspects)

    source_aspects["a"] = 9.0
    assert dict(snap.aspects) == {"a": 1.0}

    with pytest.raises(TypeError):
        snap.aspects["b"] = 2.0


@pytest.mark.parametrize(
    ("layout", "fuel_type", "given_axle", "final_drive_axle", "propshaft"),
    [
        pytest.param(None, None, None, None, None, id="not-given"),
        pytest.param("FWD", None, None, "front", False, id="fwd"),
        pytest.param("RWD", None, None, "rear", True, id="rwd"),
        pytest.param("FWD", None, "rear", "front", False, id="fwd-ratio-is-always-the-front-one"),
        pytest.param("AWD", None, None, None, True, id="awd"),
        pytest.param("AWD", "EV", "rear", "rear", False, id="dual-motor-ev"),
        pytest.param("RWD", "EV", None, "rear", False, id="rear-motor-ev"),
        pytest.param("AWD", "PHEV", "front", "front", False, id="e-awd-engine-drives-the-front"),
        pytest.param("AWD", "PHEV", "rear", "rear", True, id="awd-phev-with-propshaft"),
    ],
)
def test_drive_layout_derives_the_final_drive_axle_and_propshaft(
    layout: VehicleDrivetrain | None,
    fuel_type: VehicleFuelType | None,
    given_axle: Axle | None,
    final_drive_axle: Axle | None,
    propshaft: bool | None,
) -> None:
    assert final_drive_axle_for(layout, given_axle) == final_drive_axle
    assert has_propshaft(layout, fuel_type, final_drive_axle) is propshaft
