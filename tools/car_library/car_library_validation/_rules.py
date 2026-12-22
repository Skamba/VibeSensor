"""Plausibility rules for one vehicle configuration row, and for duplicates among rows.

A rule yields ``(rule name, what is wrong)`` pairs. ``validate_row`` adds the
row's name to the message.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise

from vibesensor.domain.tire_spec import TireSpec
from vibesensor.domain.vehicle_configuration import (
    VehicleConfiguration,
    VehicleConfigurationField,
)

type Finding = tuple[str, str]

FINAL_DRIVE_RANGE = (2.0, 15.0)
TOP_GEAR_RANGE = (0.35, 1.1)
GEAR_RATIO_RANGE = (0.35, 8.0)
TIRE_DIAMETER_RANGE_MM = (550.0, 850.0)

# `<family code> <litres>L <layout> [Turbo|Supercharged] [Diesel] [PHEV]`, or
# an EV motor count; see docs/car_library_architecture.md "Data conventions".
ENGINE_TEXT_PATTERN = re.compile(
    r"^(?:(?P<code>[A-Z][A-Z0-9]{1,7}) )?(?P<litres>\d\.\d)L "
    r"(?:I3|I4|I5|I6|V6|V8|V10|V12)(?: Turbo| Supercharged)?(?: Diesel)?(?P<phev> PHEV)?$"
    r"|^(?P<ev>Electric (?:Single|Dual) Motor)$"
)
# Brands whose rows already follow the engine-text format.
ENGINE_TEXT_BRANDS = frozenset({"Audi", "BMW"})


@dataclass(frozen=True, slots=True)
class CarLibraryValidationIssue:
    """One broken rule; ``(rule, entity)`` is what the allowlist names."""

    rule: str
    entity: str
    message: str


def validate_row(config: VehicleConfiguration) -> Iterator[CarLibraryValidationIssue]:
    entity = f"{config.brand}|{config.model_name}|{config.variant_name}"
    for check in _ROW_CHECKS:
        for rule, problem in check(config):
            yield CarLibraryValidationIssue(rule, entity, f"{_label(config)} {problem}")


def _label(config: VehicleConfiguration) -> str:
    return f"{config.brand} {config.model_name} / {config.variant_name}"


def _in_range(value: float, bounds: tuple[float, float]) -> bool:
    return bounds[0] <= value <= bounds[1]


def _drivetrain_badges(config: VehicleConfiguration) -> Iterator[Finding]:
    name = config.variant_name.lower()
    drivetrain = config.drivetrain
    if drivetrain != "AWD" and any(
        badge in name for badge in ("xdrive", "quattro", "4matic")
    ):
        yield (
            "badge_requires_awd",
            f"has an AWD badge in its name but drivetrain={drivetrain!r}",
        )
    if drivetrain != "RWD" and "edrive" in name:
        yield (
            "edrive_requires_rwd",
            f"has an eDrive badge in its name but drivetrain={drivetrain!r}",
        )


def _ratios(config: VehicleConfiguration) -> Iterator[Finding]:
    final_drive = config.driven_final_drive_ratio
    if final_drive is not None and not _in_range(final_drive, FINAL_DRIVE_RANGE):
        yield (
            "final_drive_ratio_range",
            f"has implausible final_drive_ratio={final_drive}",
        )
    top_gear = config.top_gear_ratio
    if top_gear is not None and not _in_range(top_gear, TOP_GEAR_RANGE):
        yield "top_gear_ratio_range", f"has implausible top_gear_ratio={top_gear}"
    gears = config.gear_ratios or ()
    if not all(_in_range(gear, GEAR_RATIO_RANGE) for gear in gears):
        yield "gear_ratio_range", f"has implausible gear_ratios={gears!r}"
    # An S tronic's gears sit on two output shafts with different final drives, so
    # its published ratios need not descend.
    elif "s tronic" not in config.transmission_name.lower() and any(
        later >= earlier for earlier, later in pairwise(gears)
    ):
        yield "gear_ratio_order", "must keep descending gear ratios"


def _gearbox_type(config: VehicleConfiguration) -> Iterator[Finding]:
    gearbox = config.transmission_name
    single_speed = "single-speed" in gearbox.lower()
    if config.fuel_type == "EV" and not single_speed:
        yield (
            "pure_ev_requires_single_speed",
            f"is EV but gearbox {gearbox!r} is not single-speed",
        )
    if config.fuel_type == "ICE" and single_speed:
        yield (
            "ice_must_not_use_single_speed",
            f"is ICE but gearbox {gearbox!r} is single-speed",
        )


def _engine_text(config: VehicleConfiguration) -> Iterator[Finding]:
    if config.brand not in ENGINE_TEXT_BRANDS:
        return
    engine = config.engine_name or ""
    match = ENGINE_TEXT_PATTERN.match(engine)
    if match is None:
        yield (
            "engine_text_format",
            f"engine {engine!r} does not read "
            "'<code> <litres>L <layout> [Turbo|Supercharged] [Diesel] [PHEV]'",
        )
        return
    fuel = "EV" if match["ev"] else "PHEV" if match["phev"] else "ICE"
    if fuel != config.fuel_type:
        yield (
            "engine_text_fuel_type",
            f"engine {engine!r} implies {fuel} but fuel_type={config.fuel_type!r}",
        )
    code = "Electric" if match["ev"] else match["code"] or f"{match['litres']}L"
    if config.engine_code != code:
        yield (
            "engine_code_mismatch",
            f"engine_code={config.engine_code!r} does not match engine {engine!r} "
            f"(expected {code!r})",
        )


def _final_drive_layout(config: VehicleConfiguration) -> Iterator[Finding]:
    rule = "drivetrain_final_drive_layout"
    front, rear = config.final_drive_front, config.final_drive_rear
    if config.drivetrain == "FWD" and rear is not None:
        yield rule, "is FWD but still sets final_drive_rear"
    if config.drivetrain == "RWD" and front is not None:
        yield rule, "is RWD but still sets final_drive_front"
    if (
        config.drivetrain == "AWD"
        and config.fuel_type != "EV"
        and front is not None
        and front == rear
    ):
        yield (
            rule,
            "copies one final drive into final_drive_front and final_drive_rear; "
            "store a single published ratio as final_drive_rear",
        )
    if config.driven_final_drive_ratio is None and not _explains_missing(
        config, "final drive"
    ):
        yield (
            rule,
            "does not expose any driven final-drive ratio "
            "and has no unresolved final-drive item saying why",
        )


def _top_gear(config: VehicleConfiguration) -> Iterator[Finding]:
    if config.fuel_type == "EV":
        if config.top_gear_ratio is not None:
            yield (
                "ev_top_gear",
                "is EV but sets top_gear_ratio; an EV's reduction ratio "
                "is its final drive and it has no top gear",
            )
    elif config.top_gear_ratio is None and not _explains_missing(config, "top gear"):
        yield (
            "missing_top_gear",
            "has no top_gear_ratio and no unresolved top-gear item saying why",
        )


def _explains_missing(config: VehicleConfiguration, ratio: str) -> bool:
    """Whether an ``unresolved`` item names *ratio*, a row that leaves it out must say why.

    The item may write it spaced, hyphenated or as the field name ("Final
    drive", "final-drive", "final_drive_ratio").
    """

    return any(
        ratio in re.sub(r"[-_\s]+", " ", issue.item.casefold())
        for issue in config.unresolved
    )


def _tires(config: VehicleConfiguration) -> Iterator[Finding]:
    tires = [("default tire", config.default_tire)]
    for option in config.tire_options:
        tires += [
            (f"{option.name} front tire", option.tire_setup.front),
            (f"{option.name} rear tire", option.tire_setup.rear),
        ]
    for name, tire in tires:
        if not _in_range(tire.diameter_mm, TIRE_DIAMETER_RANGE_MM):
            yield (
                "tire_diameter_range",
                f"{name} has implausible diameter_mm={tire.diameter_mm:.1f}",
            )


def _field_metadata(config: VehicleConfiguration) -> Iterator[Finding]:
    required: list[VehicleConfigurationField] = [
        "drivetrain",
        "tire_dimensions",
        "transmission_name",
    ]
    if config.top_gear_ratio is not None:
        required.append("top_gear_ratio")
    if config.final_drive_front is not None:
        required.append("final_drive_front")
    if config.final_drive_rear is not None:
        required.append("final_drive_rear")
    if config.gear_ratios is not None:
        required.append("gear_ratios")
    missing = sorted(field for field in required if config.metadata_for(field) is None)
    if missing:
        yield "missing_field_metadata", f"has no metadata for {', '.join(missing)}"


_ROW_CHECKS: tuple[Callable[[VehicleConfiguration], Iterator[Finding]], ...] = (
    _drivetrain_badges,
    _ratios,
    _gearbox_type,
    _engine_text,
    _final_drive_layout,
    _top_gear,
    _tires,
    _field_metadata,
)


def validate_duplicates(
    configs: Sequence[VehicleConfiguration],
) -> Iterator[CarLibraryValidationIssue]:
    """Rows with the same names and math, or the same name spelled two ways."""

    by_identity: defaultdict[Hashable, list[VehicleConfiguration]] = defaultdict(list)
    by_name: defaultdict[Hashable, list[VehicleConfiguration]] = defaultdict(list)
    for config in configs:
        if config.id:
            by_identity[_identity(config)].append(config)
            by_name[_normalized_name(config)].append(config)

    for group in by_identity.values():
        yield from _duplicates(
            group, "duplicate_vehicle_configuration", "shares normalized identity with"
        )
    for group in by_name.values():
        spellings = {(c.brand, c.model_name, c.variant_name) for c in group}
        if len(spellings) > 1 and len({_identity(c) for c in group}) > 1:
            yield from _duplicates(
                group,
                "near_duplicate_vehicle_configuration",
                "matches another row after label normalization but has different math:",
            )


def _duplicates(
    group: Sequence[VehicleConfiguration], rule: str, problem: str
) -> Iterator[CarLibraryValidationIssue]:
    ids = sorted(str(config.id) for config in group)
    if len(ids) < 2:
        return
    for config in group:
        others = ", ".join(other for other in ids if other != config.id)
        yield CarLibraryValidationIssue(
            rule, str(config.id), f"{_label(config)} {problem} {others}"
        )


def _normalized_name(config: VehicleConfiguration) -> tuple[str, ...]:
    return tuple(
        _normalize(name)
        for name in (config.brand, config.model_name, config.variant_name)
    )


def _identity(config: VehicleConfiguration) -> Hashable:
    return (
        _normalized_name(config),
        config.drivetrain,
        config.fuel_type,
        _normalize(config.transmission_name),
        _rounded(config.top_gear_ratio),
        _rounded(config.final_drive_front),
        _rounded(config.final_drive_rear),
        _tire_size(config.default_tire),
    )


def _normalize(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", label.casefold())


def _rounded(ratio: float | None) -> float | None:
    return None if ratio is None else round(ratio, 4)


def _tire_size(tire: TireSpec) -> tuple[float, float, float]:
    return (round(tire.width_mm, 1), round(tire.aspect_pct, 1), round(tire.rim_in, 1))
