"""Tire and order references refuse invalid inputs instead of producing wrong frequencies."""

from __future__ import annotations

from math import inf, nan

import pytest
from test_support.core import TEST_CAR_ASPECTS

from vibesensor.common.units import KMH_TO_MPS
from vibesensor.domain.car import Car
from vibesensor.domain.order_reference import OrderReferenceSpec, order_reference_spec_from_mapping
from vibesensor.domain.tire_spec import AxleTireSetup, TireSpec

_D = {"tire_width_mm": 285.0, "tire_aspect_pct": 30.0, "rim_in": 21.0}


@pytest.mark.parametrize(
    "aspects",
    [
        pytest.param({"tire_aspect_pct": 30.0, "rim_in": 21.0}, id="missing-width"),
        pytest.param({"tire_width_mm": 285.0, "rim_in": 21.0}, id="missing-aspect"),
        pytest.param({"tire_width_mm": 285.0, "tire_aspect_pct": 30.0}, id="missing-rim"),
        pytest.param({**_D, "tire_width_mm": 0}, id="zero-width"),
        pytest.param({**_D, "tire_aspect_pct": 0}, id="zero-aspect"),
        pytest.param({**_D, "rim_in": 0}, id="zero-rim"),
        pytest.param({**_D, "tire_width_mm": -1}, id="negative-width"),
        pytest.param({**_D, "tire_width_mm": nan}, id="nan-width"),
        pytest.param({**_D, "tire_aspect_pct": inf}, id="inf-aspect"),
    ],
)
def test_tire_spec_from_aspects_rejects_invalid_inputs(aspects: dict[str, float]) -> None:
    assert TireSpec.from_aspects(aspects) is None


def test_car_tire_circumference_no_aspects_returns_none() -> None:
    """Car.tire_circumference_m returns None when car has no tire aspects."""
    car = Car(name="No Tires")
    assert car.tire_circumference_m is None


def _default_spec() -> OrderReferenceSpec:
    spec = order_reference_spec_from_mapping(TEST_CAR_ASPECTS)
    assert spec is not None
    return spec


def test_engine_rpm_from_speed_kmh_non_finite_inputs_return_none() -> None:
    """Non-finite inputs must return None to avoid propagating nan/inf."""
    spec = _default_spec()
    assert spec.engine_rpm_from_speed_kmh(float("nan")) is None
    assert spec.engine_rpm_from_speed_kmh(float("inf")) is None


def test_engine_hz_returns_none_without_gear() -> None:
    """engine_hz returns None when gear ratio is zero."""
    tire = TireSpec(width_mm=285.0, aspect_pct=30.0, rim_in=21.0)
    spec = OrderReferenceSpec(
        tire_setup=AxleTireSetup.square(tire),
        final_drive_ratio=3.08,
        current_gear_ratio=0.0,
        speed_uncertainty_pct=1.0,
        tire_diameter_uncertainty_pct=1.0,
        final_drive_uncertainty_pct=0.1,
        gear_uncertainty_pct=0.2,
    )
    assert spec.engine_hz(10.0) is None


def test_wheel_hz_is_speed_over_the_tire_circumference() -> None:
    spec = _default_spec()
    circumference_m = spec.tire_circumference_m

    assert spec.wheel_hz(27.78) == pytest.approx(27.78 / circumference_m, abs=1e-9)
    assert spec.wheel_hz_from_speed_kmh(100.0) == pytest.approx(
        100.0 * KMH_TO_MPS / circumference_m, abs=1e-9
    )


@pytest.mark.parametrize(
    ("speed", "unit"),
    [(0.0, "kmh"), (-10.0, "kmh"), (0.0, "mps")],
    ids=["kmh-zero-speed", "kmh-neg-speed", "mps-zero-speed"],
)
def test_wheel_hz_returns_none_for_a_car_not_moving_forward(speed: float, unit: str) -> None:
    spec = _default_spec()
    wheel_hz = spec.wheel_hz_from_speed_kmh(speed) if unit == "kmh" else spec.wheel_hz(speed)
    assert wheel_hz is None


def test_engine_rpm_turns_the_wheel_through_final_drive_and_gear() -> None:
    spec = _default_spec()
    wheel_hz = spec.wheel_hz_from_speed_kmh(36.0)
    assert wheel_hz is not None

    assert spec.engine_rpm_from_speed_kmh(36.0) == pytest.approx(
        wheel_hz * spec.final_drive_ratio * spec.current_gear_ratio * 60.0
    )
