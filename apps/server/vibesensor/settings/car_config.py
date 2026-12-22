"""Shared car-configuration contracts and helpers."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, NotRequired, TypedDict, cast

from pydantic import AfterValidator, StringConstraints

from vibesensor.domain.analysis_settings import ANALYSIS_SETTINGS_DEFAULTS
from vibesensor.domain.car import Car, CarOrderReferenceSourceStatus, CarOrderReferenceStatus
from vibesensor.domain.drive_layout import Axle
from vibesensor.domain.engine_profile import (
    EngineLayout,
    EngineProfile,
    EngineProfilePayload,
    engine_profile_payload,
)
from vibesensor.domain.tire_spec import TireSpeedAxle
from vibesensor.domain.vehicle_configuration import (
    VehicleDrivetrain,
    VehicleFieldConfidence,
    VehicleFuelType,
)
from vibesensor.settings.analysis_settings_schema import (
    analysis_setting_range,
    sanitize_analysis_settings,
)
from vibesensor.settings.settings_types import (
    AnalysisSettingsPayload,
    analysis_settings_payload_from_mapping,
)

__all__ = [
    "CarAspectsUpdatePayload",
    "CarConfigPayload",
    "CarConfigUpdatePayload",
    "CarOrderReferenceStatusPayload",
    "CarsSnapshot",
    "car_from_persistence_dict",
    "car_order_reference_status_payload_from_domain",
    "car_order_reference_status_from_mapping",
    "car_to_persistence_dict",
    "drive_layout_or_none",
    "engine_profile_or_none",
    "final_drive_axle_or_none",
    "fuel_type_or_none",
    "needs_library_fields",
    "new_car_id",
    "optional_text",
    "replace_car",
]


_CarText = Annotated[str, StringConstraints(min_length=1, max_length=64)]


class CarOrderReferenceStatusPayload(TypedDict):
    """Persisted/HTTP confidence metadata for selected drivetrain order-reference values.

    Confidence values stay plain strings at this boundary;
    ``car_order_reference_status_from_mapping`` keeps only the known vocabulary.
    """

    selection_source_status: CarOrderReferenceSourceStatus
    requires_manual_confirmation: bool
    tire_dimensions_confidence: NotRequired[str | None]
    final_drive_ratio_confidence: NotRequired[str | None]
    current_gear_ratio_confidence: NotRequired[str | None]
    transmission_name: NotRequired[str | None]
    transmission_confidence: NotRequired[str | None]


def _possible_engine_profile(payload: EngineProfilePayload) -> EngineProfilePayload:
    """Reject a profile no engine has (``EngineProfile`` says why)."""
    EngineProfile(
        layout=payload["layout"],
        cylinders=payload["cylinders"],
        bank_angle_deg=payload.get("bank_angle_deg"),
    )
    return payload


class CarConfigPayload(TypedDict):
    """One car profile as persisted in the settings snapshot and served over HTTP."""

    id: str
    name: str
    type: str
    aspects: AnalysisSettingsPayload
    variant: NotRequired[str | None]
    order_reference_status: NotRequired[CarOrderReferenceStatusPayload | None]
    fuel_type: NotRequired[VehicleFuelType | None]
    drive_layout: NotRequired[VehicleDrivetrain | None]
    """FWD/RWD/AWD; absent when the owner did not give it."""
    final_drive_axle: NotRequired[Axle | None]
    """The axle the final drive belongs to: the driven one, or the library's for AWD."""
    engine_profile: NotRequired[EngineProfilePayload | None]
    """Engine layout and cylinder count; absent when not known and for an EV."""


class CarAspectsUpdatePayload(TypedDict, total=False):
    """``AnalysisSettingsPayload`` as a car request sends it: each value within its bounds.

    A value outside ``ANALYSIS_SETTINGS_BOUNDS`` is refused with a 422 that names
    the field; it is never clamped and saved as if the user had typed it.
    """

    tire_width_mm: Annotated[float, analysis_setting_range("tire_width_mm")]
    tire_aspect_pct: Annotated[float, analysis_setting_range("tire_aspect_pct")]
    rim_in: Annotated[float, analysis_setting_range("rim_in")]
    front_tire_width_mm: Annotated[float, analysis_setting_range("front_tire_width_mm")]
    front_tire_aspect_pct: Annotated[float, analysis_setting_range("front_tire_aspect_pct")]
    front_rim_in: Annotated[float, analysis_setting_range("front_rim_in")]
    rear_tire_width_mm: Annotated[float, analysis_setting_range("rear_tire_width_mm")]
    rear_tire_aspect_pct: Annotated[float, analysis_setting_range("rear_tire_aspect_pct")]
    rear_rim_in: Annotated[float, analysis_setting_range("rear_rim_in")]
    default_axle_for_speed: TireSpeedAxle
    final_drive_ratio: Annotated[float, analysis_setting_range("final_drive_ratio")] | None
    current_gear_ratio: Annotated[float, analysis_setting_range("current_gear_ratio")] | None
    speed_uncertainty_pct: Annotated[float, analysis_setting_range("speed_uncertainty_pct")]
    tire_diameter_uncertainty_pct: Annotated[
        float, analysis_setting_range("tire_diameter_uncertainty_pct")
    ]
    final_drive_uncertainty_pct: Annotated[
        float, analysis_setting_range("final_drive_uncertainty_pct")
    ]
    gear_uncertainty_pct: Annotated[float, analysis_setting_range("gear_uncertainty_pct")]
    tire_deflection_factor: Annotated[float, analysis_setting_range("tire_deflection_factor")]


class CarConfigUpdatePayload(TypedDict, total=False):
    """Create/update request body for one car profile; omitted or null fields stay unchanged."""

    name: _CarText | None
    type: _CarText | None
    aspects: CarAspectsUpdatePayload | None
    variant: _CarText | None
    order_reference_status: CarOrderReferenceStatusPayload | None
    fuel_type: VehicleFuelType | None
    drive_layout: VehicleDrivetrain | None
    final_drive_axle: Axle | None
    engine_profile: Annotated[EngineProfilePayload, AfterValidator(_possible_engine_profile)] | None


@dataclass(slots=True)
class CarsSnapshot:
    """Car profiles plus the active selection, as held in memory and served over HTTP."""

    cars: list[CarConfigPayload]
    active_car_id: str | None


def new_car_id() -> str:
    """Generate a new unique car configuration ID."""
    return str(uuid.uuid4())


def replace_car(car: Car, **changes: Any) -> Car:
    """*car* with *changes* to its constructor arguments (``Car`` normalizes the rest)."""
    current: dict[str, Any] = {
        "id": car.id,
        "name": car.name,
        "car_type": car.car_type,
        "aspects": car.aspects,
        "variant": car.variant,
        "order_reference_status": car.order_reference_status,
        "fuel_type": car.fuel_type,
        "drive_layout": car.drive_layout,
        "final_drive_axle": car.final_drive_axle,
        "engine_profile": car.engine_profile,
    }
    return Car(**(current | changes))


def car_from_persistence_dict(payload: Mapping[str, object]) -> Car:
    """Decode one persisted/shared car payload into the canonical domain object."""

    raw_aspects = payload.get("aspects")
    # Only tuning values have defaults; tire size and ratios stay absent when unknown.
    aspects: dict[str, object] = dict(ANALYSIS_SETTINGS_DEFAULTS)
    if isinstance(raw_aspects, Mapping):
        aspects.update(sanitize_analysis_settings(raw_aspects))
    raw_order_reference_status = payload.get("order_reference_status")
    return Car(
        id=optional_text(payload.get("id"), max_length=128) or new_car_id(),
        name=optional_text(payload.get("name"), max_length=64) or "Unnamed Car",
        car_type=optional_text(payload.get("type"), max_length=32) or "sedan",
        aspects=aspects,
        variant=optional_text(payload.get("variant"), max_length=64),
        order_reference_status=(
            car_order_reference_status_from_mapping(raw_order_reference_status)
            if isinstance(raw_order_reference_status, Mapping)
            else None
        ),
        fuel_type=fuel_type_or_none(payload.get("fuel_type")),
        drive_layout=drive_layout_or_none(payload.get("drive_layout")),
        final_drive_axle=final_drive_axle_or_none(payload.get("final_drive_axle")),
        engine_profile=engine_profile_or_none(payload.get("engine_profile")),
    )


def fuel_type_or_none(value: object) -> VehicleFuelType | None:
    """Keep only the known powertrain vocabulary (ICE/PHEV/EV)."""
    if value in {"ICE", "PHEV", "EV"}:
        return value
    return None


def drive_layout_or_none(value: object) -> VehicleDrivetrain | None:
    """Keep only the known drive layouts (FWD/RWD/AWD)."""
    if value in {"FWD", "RWD", "AWD"}:
        return value
    return None


def final_drive_axle_or_none(value: object) -> Axle | None:
    """Keep only a front or rear axle."""
    if value in {"front", "rear"}:
        return value
    return None


def needs_library_fields(car: Car) -> bool:
    """Whether a saved library car lacks a field the library can fill.

    See ``car_library.with_library_fields``: the drive layout, the powertrain
    and (except for an EV) the engine profile.
    """
    return bool(car.variant) and (
        car.drive_layout is None
        or car.fuel_type is None
        or (car.engine_profile is None and car.fuel_type != "EV")
    )


def engine_profile_or_none(value: object) -> EngineProfile | None:
    """Keep only a possible engine profile; anything else is unknown."""
    if not isinstance(value, Mapping):
        return None
    cylinders = value.get("cylinders")
    bank_angle = value.get("bank_angle_deg")
    if not isinstance(cylinders, int) or not isinstance(bank_angle, int | None):
        return None
    try:
        return EngineProfile(
            layout=cast(EngineLayout, value.get("layout")),
            cylinders=cylinders,
            bank_angle_deg=bank_angle,
        )
    except ValueError:
        return None


def car_to_persistence_dict(car: Car) -> CarConfigPayload:
    """Serialize a domain ``Car`` to a plain dict for JSON persistence."""
    payload: CarConfigPayload = {
        "id": car.id,
        "name": car.name,
        "type": car.car_type,
        "aspects": analysis_settings_payload_from_mapping(car.aspects),
    }
    if car.variant:
        payload["variant"] = car.variant
    if car.order_reference_status is not None:
        payload["order_reference_status"] = car_order_reference_status_payload_from_domain(
            car.order_reference_status
        )
    if car.fuel_type is not None:
        payload["fuel_type"] = car.fuel_type
    if car.drive_layout is not None:
        payload["drive_layout"] = car.drive_layout
    if car.final_drive_axle is not None:
        payload["final_drive_axle"] = car.final_drive_axle
    if car.engine_profile is not None:
        payload["engine_profile"] = engine_profile_payload(car.engine_profile)
    return payload


def car_order_reference_status_from_mapping(
    payload: Mapping[str, object],
) -> CarOrderReferenceStatus:
    selection_source_status = payload.get("selection_source_status")
    if selection_source_status not in {"exact_row", "manual_entry"}:
        selection_source_status = "manual_entry"
    return CarOrderReferenceStatus(
        selection_source_status=cast(CarOrderReferenceSourceStatus, selection_source_status),
        tire_dimensions_confidence=_optional_confidence(payload.get("tire_dimensions_confidence")),
        final_drive_ratio_confidence=_optional_confidence(
            payload.get("final_drive_ratio_confidence")
        ),
        current_gear_ratio_confidence=_optional_confidence(
            payload.get("current_gear_ratio_confidence")
        ),
        transmission_name=optional_text(payload.get("transmission_name"), max_length=128),
        transmission_confidence=_optional_confidence(payload.get("transmission_confidence")),
    )


def car_order_reference_status_payload_from_domain(
    status: CarOrderReferenceStatus,
) -> CarOrderReferenceStatusPayload:
    payload: CarOrderReferenceStatusPayload = {
        "selection_source_status": status.selection_source_status,
        "requires_manual_confirmation": status.requires_manual_confirmation,
    }
    if status.tire_dimensions_confidence is not None:
        payload["tire_dimensions_confidence"] = status.tire_dimensions_confidence
    if status.final_drive_ratio_confidence is not None:
        payload["final_drive_ratio_confidence"] = status.final_drive_ratio_confidence
    if status.current_gear_ratio_confidence is not None:
        payload["current_gear_ratio_confidence"] = status.current_gear_ratio_confidence
    if status.transmission_name is not None:
        payload["transmission_name"] = status.transmission_name
    if status.transmission_confidence is not None:
        payload["transmission_confidence"] = status.transmission_confidence
    return payload


def optional_text(value: object, *, max_length: int) -> str | None:
    """*value* as trimmed text of at most *max_length* characters; ``None`` when empty."""
    if value is None:
        return None
    text = str(value).strip()[:max_length]
    return text or None


def _optional_confidence(value: object) -> VehicleFieldConfidence | None:
    if value in {
        "official_exact",
        "official_derived",
        "reputable_secondary_crosschecked",
        "family_default",
        "unverified",
        "user_confirmed",
    }:
        return value
    return None
