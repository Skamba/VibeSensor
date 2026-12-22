"""The saved car profiles and which one is active."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from vibesensor.domain.analysis_settings import (
    ANALYSIS_SETTINGS_DEFAULTS,
    AnalysisSettingsSnapshot,
)
from vibesensor.domain.car import Car, CarOrderReferenceStatus, CarSnapshot
from vibesensor.settings.analysis_settings_codec import analysis_settings_snapshot_from_mapping
from vibesensor.settings.analysis_settings_schema import sanitize_analysis_settings
from vibesensor.settings.car_config import (
    CarConfigUpdatePayload,
    CarsSnapshot,
    car_from_persistence_dict,
    car_order_reference_status_from_mapping,
    car_to_persistence_dict,
    drive_layout_or_none,
    engine_profile_or_none,
    final_drive_axle_or_none,
    fuel_type_or_none,
    new_car_id,
    optional_text,
    replace_car,
)
from vibesensor.settings.settings_types import (
    AnalysisSettingsPayload,
    analysis_settings_payload_from_mapping,
)

if TYPE_CHECKING:
    from vibesensor.settings.settings_persistence import SettingsPersistence

_FLAT_TIRE_ASPECT_KEYS = frozenset({"tire_width_mm", "tire_aspect_pct", "rim_in"})
_AXLE_TIRE_DIMENSION_KEYS = frozenset(
    {
        "front_tire_width_mm",
        "front_tire_aspect_pct",
        "front_rim_in",
        "rear_tire_width_mm",
        "rear_tire_aspect_pct",
        "rear_rim_in",
    }
)
_AXLE_TIRE_ASPECT_KEYS = _AXLE_TIRE_DIMENSION_KEYS | {"default_axle_for_speed"}


def analysis_settings_snapshot_from_aspects(
    aspects: Mapping[str, object] | None,
) -> AnalysisSettingsSnapshot:
    """A car's analysis settings over the defaults (all defaults without aspects)."""
    values: dict[str, object] = dict(ANALYSIS_SETTINGS_DEFAULTS)
    if aspects:
        values.update(sanitize_analysis_settings(aspects))
    return analysis_settings_snapshot_from_mapping(values)


class CarSettingsService:
    """Read and change the saved cars and the active selection."""

    __slots__ = ("_settings",)

    def __init__(self, settings: SettingsPersistence) -> None:
        self._settings = settings

    def get_cars(self) -> CarsSnapshot:
        state = self._settings.state
        return CarsSnapshot(
            cars=[car_to_persistence_dict(car) for car in state.cars],
            active_car_id=state.active_car_id,
        )

    def _active_car(self) -> Car | None:
        state = self._settings.state
        return next((car for car in state.cars if car.id == state.active_car_id), None)

    def active_car_aspects(self) -> AnalysisSettingsPayload | None:
        """Return the active car's aspects as a typed analysis-settings payload."""
        car = self._active_car()
        return None if car is None else analysis_settings_payload_from_mapping(car.aspects)

    def analysis_settings_snapshot(self) -> AnalysisSettingsSnapshot:
        """The active car's analysis settings over the defaults (all defaults without one)."""
        return analysis_settings_snapshot_from_aspects(self.active_car_aspects())

    def active_car_snapshot(self) -> CarSnapshot | None:
        """Return the active car profile as a typed domain snapshot."""
        car = self._active_car()
        if car is None:
            return None
        return CarSnapshot(
            car_id=car.id,
            name=car.name,
            car_type=car.car_type,
            variant=car.variant,
            aspects=dict(car.aspects),
            order_reference_status=car.order_reference_status,
            fuel_type=car.fuel_type,
            drive_layout=car.drive_layout,
            final_drive_axle=car.final_drive_axle,
            engine_profile=car.engine_profile,
        )

    def _known_car(self, car_id: str) -> Car:
        for car in self._settings.state.cars:
            if car.id == car_id:
                return car
        raise ValueError(f"Unknown car id: {car_id}")

    def set_active_car(self, car_id: str) -> CarsSnapshot:
        with self._settings.lock:
            self._known_car(car_id)
            state = self._settings.state
            self._settings.commit(
                replace(state, active_car_id=car_id),
                action="set_active_car",
                before=state.active_car_id,
                after=car_id,
                car_id=car_id,
            )
            return self.get_cars()

    def add_car(self, car_data: CarConfigUpdatePayload) -> CarsSnapshot:
        car = car_from_persistence_dict({**car_data, "id": new_car_id()})
        with self._settings.lock:
            state = self._settings.state
            self._settings.commit(
                replace(state, cars=(*state.cars, car)),
                action="add_car",
                before=None,
                after=car_to_persistence_dict(car),
                car_id=car.id,
            )
            return self.get_cars()

    def update_car(self, car_id: str, car_data: CarConfigUpdatePayload) -> CarsSnapshot:
        with self._settings.lock:
            car = self._known_car(car_id)
            self._replace_car(car, _updated_car(car, car_data), action="update_car")
            return self.get_cars()

    def update_active_car_aspects(
        self, aspects: AnalysisSettingsPayload
    ) -> AnalysisSettingsPayload:
        with self._settings.lock:
            car = self._active_car()
            if car is None:
                raise ValueError("No active car configured")
            new_aspects, status = _changed_aspects(car, aspects)
            updated = replace_car(car, aspects=new_aspects, order_reference_status=status)
            self._replace_car(car, updated, action="update_active_car_aspects")
            return analysis_settings_payload_from_mapping(updated.aspects)

    def _replace_car(self, car: Car, updated: Car, *, action: str) -> None:
        state = self._settings.state
        self._settings.commit(
            replace(state, cars=tuple(updated if other is car else other for other in state.cars)),
            action=action,
            before=car_to_persistence_dict(car),
            after=car_to_persistence_dict(updated),
            car_id=car.id,
        )

    def delete_car(self, car_id: str) -> CarsSnapshot:
        with self._settings.lock:
            car = self._known_car(car_id)
            state = self._settings.state
            remaining = tuple(other for other in state.cars if other is not car)
            if not remaining:
                raise ValueError("Cannot delete the last car")
            active_car_id = (
                remaining[0].id if state.active_car_id == car_id else state.active_car_id
            )
            self._settings.commit(
                replace(state, cars=remaining, active_car_id=active_car_id),
                action="delete_car",
                before=car_to_persistence_dict(car),
                after=None,
                car_id=car_id,
                active_car_id=active_car_id,
            )
            return self.get_cars()


def _updated_car(car: Car, car_data: CarConfigUpdatePayload) -> Car:
    """*car* with the fields that *car_data* gives; the others stay as they are."""
    changes = car_data.get("aspects") or {}
    aspects, status = _changed_aspects(car, changes)
    given_status = car_data.get("order_reference_status")
    if given_status is not None:
        # An explicit status replaces the one that follows from the edited aspects.
        status = _without_unknown_ratios(
            car_order_reference_status_from_mapping(given_status), changes
        )
    drive_layout = drive_layout_or_none(car_data.get("drive_layout")) or car.drive_layout
    # An AWD car's final-drive axle comes from its library gearbox (which axle
    # the engine drives): it holds while the layout is kept, also when the owner
    # corrects or clears the ratio itself.
    final_drive_axle = final_drive_axle_or_none(car_data.get("final_drive_axle"))
    if final_drive_axle is None and drive_layout == car.drive_layout:
        final_drive_axle = car.final_drive_axle
    return replace_car(
        car,
        name=optional_text(car_data.get("name"), max_length=64) or car.name,
        car_type=optional_text(car_data.get("type"), max_length=32) or car.car_type,
        aspects=aspects,
        variant=(
            optional_text(car_data["variant"], max_length=64)
            if "variant" in car_data
            else car.variant
        ),
        order_reference_status=status,
        fuel_type=fuel_type_or_none(car_data.get("fuel_type")) or car.fuel_type,
        drive_layout=drive_layout,
        final_drive_axle=final_drive_axle,
        engine_profile=(
            engine_profile_or_none(car_data.get("engine_profile")) or car.engine_profile
        ),
    )


def _changed_aspects(
    car: Car, changes: Mapping[str, object]
) -> tuple[AnalysisSettingsPayload, CarOrderReferenceStatus | None]:
    """The aspects of *car* after the valid *changes*, and where its references now come from.

    A changed reference is the user's own; an untouched one keeps its provenance.
    An explicit null ratio means "unknown" and drops the stored value.
    """
    updates = sanitize_analysis_settings(changes)
    aspects = analysis_settings_payload_from_mapping(car.aspects)
    # One tire size for the whole car replaces the per-axle sizes unless the
    # update gives those too; which axle the speed follows is no tire size.
    if _FLAT_TIRE_ASPECT_KEYS & updates.keys() and not _AXLE_TIRE_DIMENSION_KEYS & updates.keys():
        aspects = analysis_settings_payload_from_mapping(
            {key: value for key, value in aspects.items() if key not in _AXLE_TIRE_ASPECT_KEYS}
        )
    aspects.update(updates)
    if _is_explicit_null(changes, "final_drive_ratio"):
        aspects.pop("final_drive_ratio", None)
    if _is_explicit_null(changes, "current_gear_ratio"):
        aspects.pop("current_gear_ratio", None)

    status = car.order_reference_status
    tires = bool((_FLAT_TIRE_ASPECT_KEYS | _AXLE_TIRE_ASPECT_KEYS) & updates.keys())
    final_drive = "final_drive_ratio" in updates
    top_gear = "current_gear_ratio" in updates
    if tires or final_drive or top_gear:
        status = status or CarOrderReferenceStatus(selection_source_status="manual_entry")
        status = status.with_user_confirmed_fields(
            tire_dimensions=tires, final_drive_ratio=final_drive, current_gear_ratio=top_gear
        )
    if status is not None:
        status = _without_unknown_ratios(status, changes)
    return aspects, status


def _without_unknown_ratios(
    status: CarOrderReferenceStatus, changes: Mapping[str, object]
) -> CarOrderReferenceStatus:
    """Drop the confidence of a ratio that *changes* sets to unknown."""
    if _is_explicit_null(changes, "final_drive_ratio"):
        status = replace(status, final_drive_ratio_confidence=None)
    if _is_explicit_null(changes, "current_gear_ratio"):
        status = replace(status, current_gear_ratio_confidence=None)
    return status


def _is_explicit_null(values: Mapping[str, object], key: str) -> bool:
    return key in values and values[key] is None
