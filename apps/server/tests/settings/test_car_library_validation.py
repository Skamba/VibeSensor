"""Focused regression coverage for canonical car-data validation."""

from __future__ import annotations

from dataclasses import replace

import pytest
from car_library_validation import (
    ensure_valid_vehicle_library,
    load_car_library_validation_allowlist,
    validate_vehicle_configurations,
)

from vibesensor.domain.tire_spec import AxleTireSetup, TireSpec
from vibesensor.domain.vehicle_configuration import (
    VehicleConfiguration,
    VehicleConfigurationIssue,
    VehicleConfigurationTireOption,
    VehicleFieldConfidence,
    VehicleFieldMetadata,
)
from vibesensor.settings.vehicle_configurations import load_vehicle_configurations


def _metadata(confidence: VehicleFieldConfidence) -> VehicleFieldMetadata:
    refs = ("test:source",) if confidence in {"official_exact", "official_derived"} else ()
    return VehicleFieldMetadata(confidence=confidence, evidence_refs=refs)


def _make_valid_vehicle_configuration() -> VehicleConfiguration:
    tire = TireSpec.from_aspects(
        {
            "tire_width_mm": 225.0,
            "tire_aspect_pct": 45.0,
            "rim_in": 18.0,
        }
    )
    assert tire is not None
    return VehicleConfiguration(
        brand="BMW",
        car_type="SUV",
        model_name="Validation Test Model",
        variant_name="xDrive30i",
        drivetrain="AWD",
        transmission_name="8-speed automatic (ZF 8HP)",
        top_gear_ratio=0.67,
        default_tire=tire,
        tire_options=(
            VehicleConfigurationTireOption(
                name='Standard 18"',
                tire_setup=AxleTireSetup.square(tire),
                metadata=_metadata("family_default"),
            ),
        ),
        fuel_type="ICE",
        engine_code="B48",
        engine_name="B48 2.0L I4 Turbo",
        final_drive_rear=3.15,
        drivetrain_metadata=_metadata("official_exact"),
        tire_metadata=_metadata("family_default"),
        transmission_metadata=_metadata("official_exact"),
        top_gear_ratio_metadata=_metadata("official_exact"),
        final_drive_rear_metadata=_metadata("official_exact"),
    )


@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        ({"final_drive_rear": 20.0}, "final_drive_ratio_range"),
        ({"top_gear_ratio": 2.0}, "top_gear_ratio_range"),
        ({"gear_ratios": (3.5, 0.1)}, "gear_ratio_range"),
        ({"gear_ratios": (3.5, 3.2, 3.4)}, "gear_ratio_order"),
        ({"default_tire": TireSpec(125.0, 20.0, 18.0)}, "tire_diameter_range"),
        ({"drivetrain": "RWD"}, "badge_requires_awd"),
        ({"variant_name": "eDrive40"}, "edrive_requires_rwd"),
        ({"transmission_name": "Single-speed fixed gear"}, "ice_must_not_use_single_speed"),
        ({"final_drive_rear_metadata": None}, "missing_field_metadata"),
    ],
)
def test_an_implausible_row_breaks_one_rule(changes: dict[str, object], rule: str) -> None:
    config = replace(
        _make_valid_vehicle_configuration(),
        gear_ratios_metadata=_metadata("official_exact"),
        **changes,
    )

    assert [issue.rule for issue in validate_vehicle_configurations([config], allowlist={})] == [
        rule
    ]


def test_s_tronic_gears_may_overlap_between_their_two_output_shafts() -> None:
    config = replace(
        _make_valid_vehicle_configuration(),
        transmission_name="7-speed S tronic",
        gear_ratios=(3.19, 2.75, 1.897, 1.04, 0.793, 0.86, 0.661),
        gear_ratios_metadata=_metadata("official_exact"),
    )

    assert not validate_vehicle_configurations([config], allowlist={})


def test_validate_vehicle_configurations_flags_layout_mismatch() -> None:
    config = _make_valid_vehicle_configuration()
    broken = replace(
        config,
        variant_name="Validation Test Variant",
        drivetrain="RWD",
        final_drive_front=3.15,
        final_drive_front_metadata=_metadata("official_exact"),
        final_drive_rear=None,
        final_drive_rear_metadata=None,
    )

    issues = validate_vehicle_configurations([broken], allowlist={})

    assert {issue.rule for issue in issues} == {"drivetrain_final_drive_layout"}
    assert any("final_drive_front" in issue.message for issue in issues)
    assert any("does not expose any driven final-drive ratio" in issue.message for issue in issues)

    copied = replace(
        config, final_drive_front=3.15, final_drive_front_metadata=_metadata("official_exact")
    )
    issues = validate_vehicle_configurations([copied], allowlist={})
    assert [issue.rule for issue in issues] == ["drivetrain_final_drive_layout"]
    assert "copies one final drive" in issues[0].message
    separate = replace(copied, final_drive_front=3.0)
    assert not validate_vehicle_configurations([separate], allowlist={})


def test_validate_vehicle_configurations_enforces_engine_text_format() -> None:
    config = _make_valid_vehicle_configuration()
    cases = {
        "engine_text_format": replace(config, engine_name="1.5L B38 turbo + electric motor (PHEV)"),
        "engine_text_fuel_type": replace(
            config,
            engine_code="B38",
            engine_name="B38 1.5L I3 Turbo PHEV",
            fuel_type="ICE",
        ),
        "engine_code_mismatch": replace(config, engine_code="2.0L"),
    }

    for rule, broken in cases.items():
        issues = validate_vehicle_configurations([broken], allowlist={})
        assert [issue.rule for issue in issues] == [rule]

    supercharged = replace(config, engine_code="3.0L", engine_name="3.0L V6 Supercharged")
    assert not validate_vehicle_configurations([supercharged], allowlist={})

    unchecked_brand = replace(config, brand="Unlisted", engine_name="2.0L I4 TFSI Turbo")
    assert not validate_vehicle_configurations([unchecked_brand], allowlist={})


_MISSING_RATIO = {
    "final drive": (
        "drivetrain_final_drive_layout",
        "final_drive_ratio",
        {
            "final_drive_front": None,
            "final_drive_front_metadata": None,
            "final_drive_rear": None,
            "final_drive_rear_metadata": None,
        },
    ),
    "top gear": (
        "missing_top_gear",
        "top_gear_ratio",
        {"top_gear_ratio": None, "top_gear_ratio_metadata": None},
    ),
}


@pytest.mark.parametrize("reference", list(_MISSING_RATIO))
def test_a_missing_ratio_needs_an_unresolved_item_naming_it(reference: str) -> None:
    """A ratio is left out, never filled in, but the row must say why.

    Both rules read the same forms: spaced, hyphenated or the field name.
    """
    rule, field_name, cleared = _MISSING_RATIO[reference]
    other = next(name for name in _MISSING_RATIO if name != reference)
    partial = replace(
        _make_valid_vehicle_configuration(),
        **cleared,
        unresolved=(VehicleConfigurationIssue(item=f"{other} check", reason="unrelated item"),),
    )

    assert [issue.rule for issue in validate_vehicle_configurations([partial], allowlist={})] == [
        rule
    ]
    for item in (
        f"{reference.capitalize()} of this variant",
        f"8HP {reference.replace(' ', '-')} value",
        f"{field_name} for this variant",
    ):
        explained = replace(
            partial,
            unresolved=(VehicleConfigurationIssue(item=item, reason="no official sheet found"),),
        )
        assert not validate_vehicle_configurations([explained], allowlist={}), item


def test_an_ev_row_has_no_top_gear_to_store_or_explain() -> None:
    """An EV's reduction ratio is its final drive; a top gear would be made up."""
    ev = replace(
        _make_valid_vehicle_configuration(),
        variant_name="iX xDrive40",
        transmission_name="Single-speed fixed gear (EV)",
        fuel_type="EV",
        engine_code="Electric",
        engine_name="Electric Dual Motor",
        top_gear_ratio=1.0,
    )

    issues = validate_vehicle_configurations([ev], allowlist={})
    assert [issue.rule for issue in issues] == ["ev_top_gear"]
    without = replace(ev, top_gear_ratio=None, top_gear_ratio_metadata=None)
    assert not validate_vehicle_configurations([without], allowlist={})


def test_validate_vehicle_configurations_accepts_low_dct_top_gear() -> None:
    config = _make_valid_vehicle_configuration()
    low_top_gear = replace(
        config,
        transmission_name="7-speed S tronic",
        top_gear_ratio=0.386,
        final_drive_rear=5.302,
    )

    issues = validate_vehicle_configurations([low_top_gear], allowlist={})

    assert not issues


def test_validate_vehicle_configurations_flags_exact_duplicate_rows() -> None:
    base = _make_valid_vehicle_configuration()
    a = replace(base, id="bmw|test|a")
    b = replace(base, id="bmw|test|b")

    issues = validate_vehicle_configurations([a, b], allowlist={})

    rules = [i.rule for i in issues]
    assert rules.count("duplicate_vehicle_configuration") == 2
    entities = sorted(i.entity for i in issues if i.rule == "duplicate_vehicle_configuration")
    assert entities == ["bmw|test|a", "bmw|test|b"]


def test_validate_vehicle_configurations_flags_fuzzy_label_collision() -> None:
    base = _make_valid_vehicle_configuration()
    a = replace(base, id="bmw|test|a", variant_name="xDrive30i")
    b = replace(
        base,
        id="bmw|test|b",
        variant_name="x Drive 30 i",
        top_gear_ratio=0.7,
        top_gear_ratio_metadata=_metadata("official_exact"),
    )

    issues = validate_vehicle_configurations([a, b], allowlist={})

    near = [i for i in issues if i.rule == "near_duplicate_vehicle_configuration"]
    assert len(near) == 2
    assert {i.entity for i in near} == {"bmw|test|a", "bmw|test|b"}


def test_validate_vehicle_configurations_distinct_rows_have_no_duplicate_issues() -> None:
    base = _make_valid_vehicle_configuration()
    a = replace(base, id="bmw|test|a", variant_name="xDrive30i")
    b = replace(
        base,
        id="bmw|test|b",
        variant_name="xDrive40i",
        top_gear_ratio=0.7,
        top_gear_ratio_metadata=_metadata("official_exact"),
    )

    issues = validate_vehicle_configurations([a, b], allowlist={})

    assert not any(
        i.rule in {"duplicate_vehicle_configuration", "near_duplicate_vehicle_configuration"}
        for i in issues
    )


def test_validate_vehicle_configurations_allowlist_silences_duplicate() -> None:
    base = _make_valid_vehicle_configuration()
    a = replace(base, id="bmw|test|a")
    b = replace(base, id="bmw|test|b")

    allowlist = {
        ("duplicate_vehicle_configuration", "bmw|test|a"): "intentional twin row",
        ("duplicate_vehicle_configuration", "bmw|test|b"): "intentional twin row",
    }

    issues = validate_vehicle_configurations([a, b], allowlist=allowlist)

    assert not [i for i in issues if i.rule == "duplicate_vehicle_configuration"]


def test_bundled_allowlist_entries_match_live_validation_issues() -> None:
    issues = validate_vehicle_configurations(load_vehicle_configurations(), allowlist={})

    assert set(load_car_library_validation_allowlist()) <= {(i.rule, i.entity) for i in issues}


def test_bundled_vehicle_library_passes_validation() -> None:
    """The app does not check these rules at startup, so bad data must fail here."""
    configs = load_vehicle_configurations()

    assert configs
    ensure_valid_vehicle_library(configs)
