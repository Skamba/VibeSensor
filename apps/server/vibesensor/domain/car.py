"""The vehicle under test and car-scoped interpretive context.

``Car`` owns identity, user-facing name, vehicle type, and geometry aspects
(tire dimensions, gear ratios) that drive order analysis. Supporting value
objects now live in dedicated modules: ``tire_spec.py`` owns tire geometry
and ``order_reference.py`` owns order-reference math. ``CarSnapshot`` stays
here as the typed internal car context attached to a run.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Literal

from vibesensor.domain.drive_layout import Axle, driven_axles, final_drive_axle_for, has_propshaft
from vibesensor.domain.engine_profile import EngineProfile
from vibesensor.domain.order_reference import (
    OrderReferenceSpec,
    normalize_order_reference_mapping,
    order_reference_mapping_from_spec,
    order_reference_spec_from_mapping,
)
from vibesensor.domain.tire_spec import AxleTireSetup, TireSpec
from vibesensor.domain.vehicle_configuration import (
    VehicleDrivetrain,
    VehicleFieldConfidence,
    VehicleFuelType,
)

__all__ = [
    "Car",
    "CarOrderReferenceStatus",
    "CarOrderReferenceSourceStatus",
    "CarSnapshot",
    "ReferenceProvenance",
    "WEAK_FIELD_CONFIDENCES",
    "reference_is_estimate",
    "reference_provenance",
]

CarOrderReferenceSourceStatus = Literal["exact_row", "manual_entry"]
ReferenceProvenance = VehicleFieldConfidence | Literal["missing"]

# Library confidences that make a reference an estimate, not a checked value.
WEAK_FIELD_CONFIDENCES: frozenset[VehicleFieldConfidence] = frozenset(
    {"family_default", "unverified"}
)


def reference_provenance(
    value: float | None, confidence: VehicleFieldConfidence | None
) -> ReferenceProvenance:
    """Where one order reference came from: ``missing`` without a value.

    A value saved without a recorded confidence was entered by the user.
    """

    if value is None:
        return "missing"
    return confidence if confidence is not None else "user_confirmed"


def reference_is_estimate(provenance: ReferenceProvenance | None) -> bool:
    """Whether a reference is a weak library value: a result resting on it is hedged.

    The one rule for the readiness capabilities, the post-run source checks
    and the UI's car pages (``weakReferenceProvenances`` in its generated
    constants). A missing reference is not an estimate.
    """

    return provenance in WEAK_FIELD_CONFIDENCES


@dataclass(frozen=True, slots=True)
class CarOrderReferenceStatus:
    """Persisted confidence metadata for selected drivetrain order-reference values."""

    selection_source_status: CarOrderReferenceSourceStatus
    tire_dimensions_confidence: VehicleFieldConfidence | None = None
    final_drive_ratio_confidence: VehicleFieldConfidence | None = None
    current_gear_ratio_confidence: VehicleFieldConfidence | None = None
    transmission_name: str | None = None
    transmission_confidence: VehicleFieldConfidence | None = None

    @property
    def requires_manual_confirmation(self) -> bool:
        """Whether the final drive or top gear is an estimate the user should confirm.

        Same rule as the car library
        (``VehicleConfiguration.requires_manual_drivetrain_confirmation``): only the
        ratios the order checks depend on count; tire size and gearbox name do not,
        and a missing ratio is "couldn't test", not something to confirm. An EV car
        keeps no top gear (``Car``), so only its reduction ratio counts. Derived on
        every load, so cars saved under an older rule follow this one.
        """

        return reference_is_estimate(self.final_drive_ratio_confidence) or (
            reference_is_estimate(self.current_gear_ratio_confidence)
        )

    def with_user_confirmed_fields(
        self,
        *,
        tire_dimensions: bool = False,
        current_gear_ratio: bool = False,
        final_drive_ratio: bool = False,
    ) -> CarOrderReferenceStatus:
        """Return a copy with the selected order-reference fields user-confirmed."""

        return CarOrderReferenceStatus(
            selection_source_status=(
                "manual_entry"
                if tire_dimensions or current_gear_ratio or final_drive_ratio
                else self.selection_source_status
            ),
            tire_dimensions_confidence=(
                "user_confirmed" if tire_dimensions else self.tire_dimensions_confidence
            ),
            final_drive_ratio_confidence=(
                "user_confirmed" if final_drive_ratio else self.final_drive_ratio_confidence
            ),
            current_gear_ratio_confidence=(
                "user_confirmed" if current_gear_ratio else self.current_gear_ratio_confidence
            ),
            transmission_name=self.transmission_name,
            transmission_confidence=self.transmission_confidence,
        )


# ---------------------------------------------------------------------------
# CarSnapshot — typed internal car context attached to a run
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CarSnapshot:
    """Typed internal car context attached to a run.

    Not an aggregate — a supporting typed internal object for run-attached
    car interpretation context.
    """

    car_id: str | None = None
    name: str | None = None
    car_type: str | None = None
    variant: str | None = None
    aspects: Mapping[str, float | str] = field(default_factory=dict)
    order_reference_status: CarOrderReferenceStatus | None = None
    fuel_type: VehicleFuelType | None = None
    drive_layout: VehicleDrivetrain | None = None
    final_drive_axle: Axle | None = None
    engine_profile: EngineProfile | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.aspects, MappingProxyType):
            object.__setattr__(self, "aspects", MappingProxyType(dict(self.aspects)))


@dataclass(frozen=True, slots=True, init=False)
class Car:
    """The vehicle under test.

    Owns identity, user-facing name, vehicle type, and geometry aspects
    (tire dimensions, gear ratios) that drive order analysis.
    """

    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    name: str = "Unnamed Car"
    car_type: str = "sedan"
    variant: str | None = None
    order_reference_status: CarOrderReferenceStatus | None = None
    # Powertrain from the car library (ICE/PHEV/EV); ``None`` when not known.
    fuel_type: VehicleFuelType | None = None
    # FWD/RWD/AWD from the car library or the owner; ``None`` when not given.
    drive_layout: VehicleDrivetrain | None = None
    # The axle the saved final drive belongs to (see ``domain.drive_layout``).
    final_drive_axle: Axle | None = None
    # Layout and cylinder count (``domain.engine_profile``); ``None`` when not
    # known, and always for an EV.
    engine_profile: EngineProfile | None = None
    order_reference_spec: OrderReferenceSpec | None = field(default=None, repr=False)
    _aspects: Mapping[str, float | str] = field(
        init=False,
        repr=False,
    )

    def __init__(
        self,
        *,
        id: str | None = None,
        name: str = "Unnamed Car",
        car_type: str = "sedan",
        aspects: Mapping[str, object] | None = None,
        variant: str | None = None,
        order_reference_status: CarOrderReferenceStatus | None = None,
        fuel_type: VehicleFuelType | None = None,
        drive_layout: VehicleDrivetrain | None = None,
        final_drive_axle: Axle | None = None,
        engine_profile: EngineProfile | None = None,
        order_reference_spec: OrderReferenceSpec | None = None,
    ) -> None:
        object.__setattr__(self, "id", id or uuid.uuid4().hex)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "car_type", car_type)
        object.__setattr__(self, "variant", variant)
        object.__setattr__(self, "order_reference_status", order_reference_status)
        object.__setattr__(self, "fuel_type", fuel_type)
        object.__setattr__(self, "drive_layout", drive_layout)
        object.__setattr__(
            self, "final_drive_axle", final_drive_axle_for(drive_layout, final_drive_axle)
        )
        object.__setattr__(self, "engine_profile", engine_profile if fuel_type != "EV" else None)
        object.__setattr__(self, "order_reference_spec", order_reference_spec)
        object.__setattr__(self, "_aspects", MappingProxyType({}))
        self._normalize_order_reference_state(aspects)

    def _normalize_order_reference_state(
        self,
        aspects: Mapping[str, object] | None,
    ) -> None:
        if not self.name or not self.name.strip():
            object.__setattr__(self, "name", "Unnamed Car")
        normalized_aspects = normalize_order_reference_mapping(aspects or {})
        spec = self.order_reference_spec or order_reference_spec_from_mapping(normalized_aspects)
        if self.fuel_type == "EV":
            # An EV has no gearbox: its reduction ratio is the final drive and it
            # has no top gear, so none is kept to confirm or to estimate RPM from.
            normalized_aspects.pop("current_gear_ratio", None)
            if spec is not None:
                spec = replace(spec, current_gear_ratio=0.0)
            status = self.order_reference_status
            if status is not None:
                object.__setattr__(
                    self,
                    "order_reference_status",
                    replace(status, current_gear_ratio_confidence=None),
                )
        object.__setattr__(self, "order_reference_spec", spec)
        if spec is not None:
            normalized_aspects = order_reference_mapping_from_spec(spec)
        object.__setattr__(self, "_aspects", MappingProxyType(normalized_aspects))

    @property
    def aspects(self) -> Mapping[str, float | str]:
        return self._aspects

    # -- queries -----------------------------------------------------------

    @property
    def driven_axles(self) -> tuple[Axle, ...]:
        """The axles the drive layout drives; empty when it was not given."""
        return driven_axles(self.drive_layout)

    @property
    def propshaft(self) -> bool | None:
        """Whether the car has a propshaft; ``None`` without a drive layout."""
        return has_propshaft(self.drive_layout, self.fuel_type, self.final_drive_axle)

    @property
    def display_name(self) -> str:
        """Human-readable name with type suffix."""
        if self.car_type:
            return f"{self.name} ({self.car_type})"
        return self.name

    @property
    def tire_setup(self) -> AxleTireSetup | None:
        spec = self.order_reference_spec
        return spec.tire_setup if spec is not None else None

    @property
    def tire_spec(self) -> TireSpec | None:
        """Parsed tire dimensions, or ``None`` if incomplete."""
        spec = self.order_reference_spec
        return spec.tire_spec if spec is not None else None

    @property
    def tire_width_mm(self) -> float | None:
        spec = self.tire_spec
        return spec.width_mm if spec is not None else None

    @property
    def tire_aspect_pct(self) -> float | None:
        spec = self.tire_spec
        return spec.aspect_pct if spec is not None else None

    @property
    def rim_in(self) -> float | None:
        """Rim diameter in inches (aspects key ``rim_in``)."""
        spec = self.tire_spec
        return spec.rim_in if spec is not None else None

    @property
    def tire_circumference_m(self) -> float | None:
        """Compute tire circumference in metres from aspect specs.

        Returns ``None`` if any required dimension is missing or invalid.
        """
        spec = self.order_reference_spec
        return spec.tire_circumference_m if spec is not None else None
