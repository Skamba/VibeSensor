"""The saved car, where its order references came from, and its snapshot attached to a run."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Literal

from vibesensor.domain.drive_layout import Axle, final_drive_axle_for
from vibesensor.domain.engine_profile import EngineProfile
from vibesensor.domain.order_reference import (
    order_reference_mapping_from_spec,
    order_reference_spec_from_mapping,
)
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
        """This status with the selected values as the user's own; itself without any."""

        confirmed: dict[str, Any] = {
            field_name: "user_confirmed"
            for field_name, given in (
                ("tire_dimensions_confidence", tire_dimensions),
                ("final_drive_ratio_confidence", final_drive_ratio),
                ("current_gear_ratio_confidence", current_gear_ratio),
            )
            if given
        }
        if not confirmed:
            return self
        return replace(self, selection_source_status="manual_entry", **confirmed)


@dataclass(frozen=True, slots=True)
class CarSnapshot:
    """The car a run is recorded with, as it was saved at that moment."""

    car_id: str | None = None
    name: str | None = None
    car_type: str | None = None
    variant: str | None = None
    aspects: Mapping[str, object] = field(default_factory=dict)
    order_reference_status: CarOrderReferenceStatus | None = None
    fuel_type: VehicleFuelType | None = None
    drive_layout: VehicleDrivetrain | None = None
    final_drive_axle: Axle | None = None
    engine_profile: EngineProfile | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.aspects, MappingProxyType):
            object.__setattr__(self, "aspects", MappingProxyType(dict(self.aspects)))


@dataclass(frozen=True, slots=True, kw_only=True)
class Car:
    """A saved car: its identity, its powertrain and the references the order math uses."""

    id: str
    name: str
    car_type: str
    # Tire sizes, ratios and uncertainties by analysis-setting key (valid values only).
    aspects: Mapping[str, object] = field(default_factory=dict)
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

    def __post_init__(self) -> None:
        aspects = dict(self.aspects)
        if self.fuel_type == "EV":
            # An EV has no gearbox: its reduction ratio is the final drive and it
            # has no top gear, so none is kept to confirm or to estimate RPM from.
            aspects.pop("current_gear_ratio", None)
            object.__setattr__(self, "engine_profile", None)
            if (status := self.order_reference_status) is not None:
                object.__setattr__(
                    self,
                    "order_reference_status",
                    replace(status, current_gear_ratio_confidence=None),
                )
        spec = order_reference_spec_from_mapping(aspects)
        if spec is not None:
            # A complete tire size is kept in one form: per axle only where the axles differ.
            aspects = dict(order_reference_mapping_from_spec(spec))
        object.__setattr__(self, "aspects", MappingProxyType(aspects))
        object.__setattr__(
            self,
            "final_drive_axle",
            final_drive_axle_for(self.drive_layout, self.final_drive_axle),
        )
