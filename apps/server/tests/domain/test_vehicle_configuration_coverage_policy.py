from __future__ import annotations

from dataclasses import replace

import pytest

from vibesensor.domain.tire_spec import TireSpec
from vibesensor.domain.vehicle_configuration import (
    VehicleConfiguration,
    VehicleDrivetrain,
    VehicleFieldConfidence,
    VehicleFieldMetadata,
)


def _default_tire() -> TireSpec:
    tire = TireSpec.from_aspects(
        {
            "tire_width_mm": 225.0,
            "tire_aspect_pct": 45.0,
            "rim_in": 18.0,
        }
    )
    assert tire is not None
    return tire


def _metadata(confidence: VehicleFieldConfidence) -> VehicleFieldMetadata:
    evidence_refs = ("test:source",) if confidence not in {"family_default", "unverified"} else ()
    return VehicleFieldMetadata(confidence=confidence, evidence_refs=evidence_refs)


def _make_exact_configuration(
    *,
    final_drive_confidence: VehicleFieldConfidence = "official_exact",
    top_gear_confidence: VehicleFieldConfidence = "official_exact",
    transmission_confidence: VehicleFieldConfidence = "official_exact",
    drivetrain_confidence: VehicleFieldConfidence = "official_exact",
    tire_confidence: VehicleFieldConfidence = "official_exact",
) -> VehicleConfiguration:
    return VehicleConfiguration(
        brand="BMW",
        car_type="Sedan",
        model_name="3 Series (G20, 2019-2025)",
        variant_name="330i",
        drivetrain="RWD",
        transmission_name="8-speed automatic (ZF 8HP)",
        top_gear_ratio=0.67,
        default_tire=_default_tire(),
        tire_options=(),
        final_drive_rear=2.81,
        drivetrain_metadata=_metadata(drivetrain_confidence),
        tire_metadata=_metadata(tire_confidence),
        transmission_metadata=_metadata(transmission_confidence),
        top_gear_ratio_metadata=_metadata(top_gear_confidence),
        final_drive_rear_metadata=_metadata(final_drive_confidence),
    )


@pytest.mark.parametrize(
    ("confidences", "expected"),
    [
        pytest.param({"top_gear": "reputable_secondary_crosschecked"}, "trusted", id="all-checked"),
        pytest.param({"tire": "family_default"}, "approximate", id="weak-tires"),
        pytest.param({"top_gear": "family_default"}, "approximate", id="weak-top-gear"),
        pytest.param({"final_drive": "unverified"}, "backlog_unverified", id="unverified-drive"),
        # The order math reads neither the gearbox name nor the drivetrain label.
        pytest.param(
            {"transmission": "unverified", "drivetrain": "unverified"}, "trusted", id="weak-labels"
        ),
    ],
)
def test_order_reference_trust_is_the_weakest_value_the_order_math_uses(
    confidences: dict[str, VehicleFieldConfidence], expected: str
) -> None:
    config = _make_exact_configuration(
        **{f"{field}_confidence": confidence for field, confidence in confidences.items()}
    )

    assert config.order_reference_trust == expected


@pytest.mark.parametrize(
    ("drivetrain", "front", "rear", "top_gear", "expected"),
    [
        # Only the driven final drive and the top gear count.
        ("FWD", "official_exact", "family_default", "official_derived", False),
        ("FWD", "unverified", "official_exact", "official_exact", True),
        ("RWD", "official_exact", "family_default", "official_exact", True),
        ("AWD", "family_default", "reputable_secondary_crosschecked", "official_exact", False),
        ("AWD", "official_exact", "official_exact", "family_default", True),
        ("RWD", "official_exact", "user_confirmed", "user_confirmed", False),
    ],
)
def test_manual_confirmation_only_for_weak_driven_ratios(
    drivetrain: VehicleDrivetrain,
    front: VehicleFieldConfidence,
    rear: VehicleFieldConfidence,
    top_gear: VehicleFieldConfidence,
    expected: bool,
) -> None:
    config = replace(
        _make_exact_configuration(top_gear_confidence=top_gear, final_drive_confidence=rear),
        drivetrain=drivetrain,
        final_drive_front=3.5,
        final_drive_front_metadata=_metadata(front),
    )

    assert config.requires_manual_drivetrain_confirmation is expected


def test_missing_final_drive_is_not_a_value_to_confirm() -> None:
    config = replace(
        _make_exact_configuration(final_drive_confidence="unverified"),
        final_drive_rear=None,
        final_drive_rear_metadata=None,
    )

    assert config.requires_manual_drivetrain_confirmation is False


def test_missing_top_gear_is_not_a_value_to_confirm() -> None:
    config = replace(
        _make_exact_configuration(top_gear_confidence="family_default"),
        top_gear_ratio=None,
        top_gear_ratio_metadata=None,
    )

    assert config.requires_manual_drivetrain_confirmation is False
