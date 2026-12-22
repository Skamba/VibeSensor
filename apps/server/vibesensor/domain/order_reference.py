"""Order-reference value object and helper math for vehicle diagnostics."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, TypedDict

from vibesensor.common.scalars import float_or
from vibesensor.common.units import KMH_TO_MPS
from vibesensor.domain.tire_spec import AxleTireSetup, TireSpec

if TYPE_CHECKING:
    from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
    from vibesensor.domain.drive_layout import Axle

__all__ = [
    "OrderFrequencies",
    "OrderReferenceSpec",
    "order_reference_mapping_from_spec",
    "order_reference_spec_from_mapping",
    "order_reference_spec_from_snapshot",
    "wheel_hz_from_speed_kmh",
]


def _wheel_hz_from_speed_mps(speed_mps: float, tire_circumference_m: float) -> float | None:
    """Wheel frequency (Hz), or ``None`` for non-positive or non-finite inputs or results."""
    if not math.isfinite(speed_mps) or speed_mps <= 0:
        return None
    if not math.isfinite(tire_circumference_m) or tire_circumference_m <= 0:
        return None
    result = speed_mps / tire_circumference_m
    return result if math.isfinite(result) else None


def wheel_hz_from_speed_kmh(speed_kmh: float, tire_circumference_m: float) -> float | None:
    """Wheel frequency (Hz), or ``None`` for non-positive or non-finite inputs or results."""
    return _wheel_hz_from_speed_mps(speed_kmh * KMH_TO_MPS, tire_circumference_m)


class OrderFrequencies(TypedDict, total=False):
    """Rotational order frequencies (Hz) per family; a family without its references is absent."""

    wheel_hz: float
    wheel_uncertainty_pct: float
    drive_hz: float
    drive_uncertainty_pct: float
    engine_hz: float
    engine_uncertainty_pct: float


@dataclass(frozen=True, slots=True)
class OrderReferenceSpec:
    """Typed owner of tire geometry and driveline/reference-order math."""

    tire_setup: AxleTireSetup
    final_drive_ratio: float
    current_gear_ratio: float
    speed_uncertainty_pct: float
    tire_diameter_uncertainty_pct: float
    final_drive_uncertainty_pct: float
    gear_uncertainty_pct: float

    @property
    def tire_circumference_m(self) -> float:
        """Resolved tire circumference in metres for order-analysis math."""
        return self.tire_setup.effective_tire_circumference_m

    @property
    def has_engine_reference(self) -> bool:
        """Whether gear ratio is set (non-zero) for engine order analysis."""
        return self.current_gear_ratio != 0.0

    @property
    def supports_wheel_reference(self) -> bool:
        """Whether wheel-order calculations have usable tire geometry."""
        return self.tire_circumference_m > 0.0

    @property
    def supports_driveshaft_reference(self) -> bool:
        """Whether driveshaft-order calculations have usable driveline data."""
        return self.supports_wheel_reference and self.final_drive_ratio > 0.0

    @property
    def supports_engine_reference(self) -> bool:
        """Whether engine-order calculations have usable gear and driveline data."""
        return self.supports_driveshaft_reference and self.has_engine_reference

    @property
    def wheel_uncertainty_pct(self) -> float:
        return _combined_relative_uncertainty(
            self.speed_uncertainty_pct / 100.0,
            self.tire_diameter_uncertainty_pct / 100.0,
        )

    @property
    def drive_uncertainty_pct(self) -> float:
        return _combined_relative_uncertainty(
            self.wheel_uncertainty_pct,
            self.final_drive_uncertainty_pct / 100.0,
        )

    @property
    def engine_uncertainty_pct(self) -> float:
        return _combined_relative_uncertainty(
            self.drive_uncertainty_pct,
            self.gear_uncertainty_pct / 100.0,
        )

    def wheel_hz(self, speed_mps: float) -> float | None:
        """Wheel rotational frequency (Hz) from vehicle speed (m/s)."""
        return _wheel_hz_from_speed_mps(speed_mps, self.tire_circumference_m)

    def wheel_hz_from_speed_kmh(self, speed_kmh: float, axle: Axle | None = None) -> float | None:
        """Wheel rotational frequency (Hz) at *speed_kmh* of the wheels on *axle*.

        ``None`` takes the effective tire (``default_axle_for_speed``).
        """
        circumference_m = self.tire_setup.axle_tire_circumference_m(axle)
        return wheel_hz_from_speed_kmh(speed_kmh, circumference_m)

    def driveshaft_hz_from_wheel_hz(self, wheel_hz: float) -> float | None:
        if not math.isfinite(wheel_hz) or wheel_hz <= 0 or not self.supports_driveshaft_reference:
            return None
        driveshaft_hz = wheel_hz * self.final_drive_ratio
        return driveshaft_hz if math.isfinite(driveshaft_hz) else None

    def engine_hz_from_wheel_hz(self, wheel_hz: float) -> float | None:
        driveshaft_hz = self.driveshaft_hz_from_wheel_hz(wheel_hz)
        if driveshaft_hz is None or not self.supports_engine_reference:
            return None
        engine_hz = driveshaft_hz * self.current_gear_ratio
        return engine_hz if math.isfinite(engine_hz) else None

    def engine_rpm_from_speed_kmh(self, speed_kmh: float) -> float | None:
        """The RPM the engine turns at in the saved gear at *speed_kmh*."""
        wheel_hz = self.wheel_hz_from_speed_kmh(speed_kmh)
        engine_hz = self.engine_hz_from_wheel_hz(wheel_hz) if wheel_hz is not None else None
        return engine_hz * 60.0 if engine_hz is not None else None

    def orders_hz_from_speed_mps(self, speed_mps: float | None) -> OrderFrequencies:
        """Order frequencies for each family the references support.

        Wheel orders need the tire, driveshaft orders also the final drive, and
        engine orders also the gear ratio; a missing reference drops only its
        own family.
        """
        orders: OrderFrequencies = {}
        if speed_mps is None or not math.isfinite(speed_mps) or speed_mps <= 0:
            return orders
        wheel_hz = self.wheel_hz(speed_mps)
        if wheel_hz is None:
            return orders
        orders["wheel_hz"] = wheel_hz
        orders["wheel_uncertainty_pct"] = self.wheel_uncertainty_pct
        drive_hz = self.driveshaft_hz_from_wheel_hz(wheel_hz)
        if drive_hz is None or drive_hz <= 0:
            return orders
        orders["drive_hz"] = drive_hz
        orders["drive_uncertainty_pct"] = self.drive_uncertainty_pct
        engine_hz = self.engine_hz_from_wheel_hz(wheel_hz)
        if engine_hz is not None and engine_hz > 0:
            orders["engine_hz"] = engine_hz
            orders["engine_uncertainty_pct"] = self.engine_uncertainty_pct
        return orders


def _combined_relative_uncertainty(*parts: float) -> float:
    sum_sq = 0.0
    for part in parts:
        if part > 0 and math.isfinite(part):
            sum_sq += part * part
    return math.sqrt(sum_sq)


def order_reference_mapping_from_spec(spec: OrderReferenceSpec) -> dict[str, float | str]:
    """Project an order-reference spec into the flat settings mapping boundary."""

    boundary_tire = spec.tire_setup.boundary_tire_spec
    payload: dict[str, float | str] = {
        "tire_width_mm": boundary_tire.width_mm,
        "tire_aspect_pct": boundary_tire.aspect_pct,
        "rim_in": boundary_tire.rim_in,
        "speed_uncertainty_pct": spec.speed_uncertainty_pct,
        "tire_diameter_uncertainty_pct": spec.tire_diameter_uncertainty_pct,
        "final_drive_uncertainty_pct": spec.final_drive_uncertainty_pct,
        "gear_uncertainty_pct": spec.gear_uncertainty_pct,
        "tire_deflection_factor": boundary_tire.deflection_factor,
    }
    # A missing ratio stays missing rather than turning into 0.0.
    if spec.final_drive_ratio > 0:
        payload["final_drive_ratio"] = spec.final_drive_ratio
    if spec.current_gear_ratio > 0:
        payload["current_gear_ratio"] = spec.current_gear_ratio
    setup = spec.tire_setup
    if setup.is_staggered or setup.default_axle_for_speed != "rear":
        payload.update(
            {
                "front_tire_width_mm": setup.front.width_mm,
                "front_tire_aspect_pct": setup.front.aspect_pct,
                "front_rim_in": setup.front.rim_in,
                "rear_tire_width_mm": setup.rear.width_mm,
                "rear_tire_aspect_pct": setup.rear.aspect_pct,
                "rear_rim_in": setup.rear.rim_in,
                "default_axle_for_speed": setup.default_axle_for_speed,
            }
        )
    return payload


def order_reference_spec_from_mapping(settings: Mapping[str, object]) -> OrderReferenceSpec | None:
    """The order references in flat *settings*, or ``None`` without a complete tire size.

    A front axle without its own tire size takes the car's one size, a rear axle
    the front's. A missing ratio or uncertainty is 0.0.
    """

    def number(key: str, default: float = 0.0) -> float:
        return float_or(settings.get(key), default)

    def tire(prefix: str) -> TireSpec | None:
        return TireSpec.from_aspects(
            {
                "tire_width_mm": number(f"{prefix}tire_width_mm"),
                "tire_aspect_pct": number(f"{prefix}tire_aspect_pct"),
                "rim_in": number(f"{prefix}rim_in"),
            },
            deflection_factor=number("tire_deflection_factor", 1.0),
        )

    front = tire("front_") or tire("")
    rear = tire("rear_") or front
    if front is None or rear is None:
        return None
    axle = settings.get("default_axle_for_speed")
    return OrderReferenceSpec(
        tire_setup=AxleTireSetup(
            front=front,
            rear=rear,
            default_axle_for_speed=axle if axle == "front" or axle == "average" else "rear",
        ),
        final_drive_ratio=number("final_drive_ratio"),
        current_gear_ratio=number("current_gear_ratio"),
        speed_uncertainty_pct=number("speed_uncertainty_pct"),
        tire_diameter_uncertainty_pct=number("tire_diameter_uncertainty_pct"),
        final_drive_uncertainty_pct=number("final_drive_uncertainty_pct"),
        gear_uncertainty_pct=number("gear_uncertainty_pct"),
    )


@lru_cache(maxsize=8)
def order_reference_spec_from_snapshot(
    snapshot: AnalysisSettingsSnapshot,
) -> OrderReferenceSpec | None:
    """Build an order-reference spec from a typed analysis-settings snapshot.

    Cached: both are frozen, and the live tick and the post-stop analysis ask
    for the same car's spec for every sample.
    """

    return order_reference_spec_from_mapping(asdict(snapshot))
