"""Exact vehicle-configuration rows used as canonical order-analysis source data."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from vibesensor.domain.engine_profile import EngineProfile, engine_profile_from_engine_text
from vibesensor.domain.tire_spec import AxleTireSetup, TireSpec

__all__ = [
    "VehicleConfiguration",
    "VehicleConfigurationConfidence",
    "VehicleConfigurationField",
    "VehicleConfigurationIssue",
    "VehicleConfigurationNote",
    "VehicleConfigurationSourceStatus",
    "VehicleConfigurationTireOption",
    "VehicleCoverageClassification",
    "VehicleDrivetrain",
    "VehicleFieldConfidence",
    "VehicleFieldMetadata",
    "VehicleFuelType",
]

VehicleFuelType = Literal["ICE", "PHEV", "EV"]
VehicleDrivetrain = Literal["FWD", "RWD", "AWD"]
VehicleConfigurationSourceStatus = Literal["exact_row"]
VehicleConfigurationConfidence = Literal[
    "high_confidence",
    "medium_confidence",
    "low_confidence",
    "no_confidence",
    "not_applicable",
]
VehicleFieldConfidence = Literal[
    "official_exact",
    "official_derived",
    "reputable_secondary_crosschecked",
    "family_default",
    "unverified",
    "user_confirmed",
]
VehicleConfigurationField = Literal[
    "final_drive_front",
    "final_drive_rear",
    "top_gear_ratio",
    "gear_ratios",
    "drivetrain",
    "tire_dimensions",
    "transmission_name",
]
VehicleCoverageClassification = Literal["trusted", "approximate", "backlog_unverified"]


def _classify_confidences(
    confidences: tuple[VehicleFieldConfidence, ...],
) -> VehicleCoverageClassification:
    """Map a tuple of field confidences onto a single coverage classification."""

    if any(confidence == "unverified" for confidence in confidences):
        return "backlog_unverified"
    if any(confidence == "family_default" for confidence in confidences):
        return "approximate"
    return "trusted"


@dataclass(frozen=True, slots=True)
class VehicleFieldMetadata:
    """Confidence and evidence metadata for one canonical vehicle field."""

    confidence: VehicleFieldConfidence
    evidence_refs: tuple[str, ...] = ()
    verified_at: str | None = None
    notes: str | None = None

    @property
    def requires_evidence_refs(self) -> bool:
        """Whether this confidence level must resolve to explicit evidence."""

        return self.confidence in {
            "official_exact",
            "official_derived",
            "reputable_secondary_crosschecked",
        }


@dataclass(frozen=True, slots=True)
class VehicleConfigurationNote:
    """A preserved verification note that is not itself runtime truth."""

    note: str
    evidence_refs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VehicleConfigurationIssue:
    """One unresolved research item attached to a canonical configuration row."""

    item: str
    reason: str
    evidence_refs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VehicleConfigurationTireOption:
    """Named tire option attached to one canonical vehicle configuration."""

    name: str
    tire_setup: AxleTireSetup
    metadata: VehicleFieldMetadata | None = None


@dataclass(frozen=True, slots=True)
class VehicleConfiguration:
    """One typed drivetrain configuration row used as order-analysis source data."""

    brand: str
    car_type: str
    model_name: str
    variant_name: str
    drivetrain: VehicleDrivetrain
    transmission_name: str
    top_gear_ratio: float | None
    """``None`` when the library has no top gear for the row (unknown)."""
    default_tire: TireSpec
    tire_options: tuple[VehicleConfigurationTireOption, ...]
    fuel_type: VehicleFuelType = "ICE"
    id: str | None = None
    market: str | None = None
    model_code: str | None = None
    body_code: str | None = None
    production_start_year: int | None = None
    production_end_year: int | None = None
    engine_code: str | None = None
    engine_name: str | None = None
    gear_ratios: tuple[float, ...] | None = None
    final_drive_front: float | None = None
    final_drive_rear: float | None = None
    transfer_case_ratio: float | None = None
    source_status: VehicleConfigurationSourceStatus = "exact_row"
    drivetrain_metadata: VehicleFieldMetadata | None = None
    transmission_metadata: VehicleFieldMetadata | None = None
    top_gear_ratio_metadata: VehicleFieldMetadata | None = None
    gear_ratios_metadata: VehicleFieldMetadata | None = None
    final_drive_front_metadata: VehicleFieldMetadata | None = None
    final_drive_rear_metadata: VehicleFieldMetadata | None = None
    tire_metadata: VehicleFieldMetadata | None = None
    configuration_confidence: VehicleConfigurationConfidence = "not_applicable"
    verification_notes: tuple[VehicleConfigurationNote, ...] = ()
    unresolved: tuple[VehicleConfigurationIssue, ...] = ()

    @property
    def engine_profile(self) -> EngineProfile | None:
        """The engine's layout and cylinder count, read from its engine text.

        ``None`` for an EV (``Electric … Motor``) or a row without engine text.
        """

        return engine_profile_from_engine_text(self.engine_name)

    @property
    def driven_final_drive_ratio(self) -> float | None:
        """Return the most relevant driven final-drive ratio for the configuration."""

        if self.drivetrain == "FWD":
            return self.final_drive_front
        if self.drivetrain == "RWD":
            return self.final_drive_rear
        if self.final_drive_rear is not None:
            return self.final_drive_rear
        return self.final_drive_front

    @property
    def driven_final_drive_axle(self) -> Literal["front", "rear"] | None:
        """The axle ``driven_final_drive_ratio`` belongs to, when the row says.

        FWD and RWD rows drive one axle. An AWD row that lists both ratios
        (a dual-motor EV, an Audi with front and rear differentials) gives the
        rear one; an AWD row with only a front ratio is an e-AWD hybrid whose
        engine drives the front axle. An AWD row with one published axle ratio
        keeps it in the rear field without saying which axle it is, so no axle
        is claimed for it.
        """

        if self.driven_final_drive_ratio is None:
            return None
        if self.drivetrain == "FWD":
            return "front"
        if self.drivetrain == "RWD":
            return "rear"
        if self.final_drive_front is None:
            return None
        return "rear" if self.final_drive_rear is not None else "front"

    def metadata_for(
        self,
        field_name: VehicleConfigurationField,
    ) -> VehicleFieldMetadata | None:
        """Return canonical metadata for *field_name* when present."""

        mapping: dict[VehicleConfigurationField, VehicleFieldMetadata | None] = {
            "drivetrain": self.drivetrain_metadata,
            "final_drive_front": self.final_drive_front_metadata,
            "final_drive_rear": self.final_drive_rear_metadata,
            "gear_ratios": self.gear_ratios_metadata,
            "tire_dimensions": self.tire_metadata,
            "top_gear_ratio": self.top_gear_ratio_metadata,
            "transmission_name": self.transmission_metadata,
        }
        return mapping[field_name]

    def order_reference_confidence(
        self,
        field_name: Literal["current_gear_ratio", "final_drive_ratio", "transmission_name"],
    ) -> VehicleFieldConfidence:
        """Return machine-readable confidence for one order-reference field."""

        if field_name == "current_gear_ratio":
            entry = self.metadata_for("top_gear_ratio")
        elif field_name == "transmission_name":
            entry = self.metadata_for("transmission_name")
        elif self.drivetrain == "FWD":
            entry = self.metadata_for("final_drive_front")
        elif self.drivetrain == "RWD":
            entry = self.metadata_for("final_drive_rear")
        else:
            entry = self.metadata_for("final_drive_rear") or self.metadata_for("final_drive_front")
        if entry is not None:
            return entry.confidence
        return "unverified"

    @property
    def coverage_policy_fields(self) -> tuple[VehicleConfigurationField, ...]:
        """The fields a researched row gives a source for.

        They include fields that only document the row (``transmission_name``,
        ``drivetrain``); ``order_reference_trust`` counts the ones the order
        math uses.
        """

        fields: list[VehicleConfigurationField] = [
            "drivetrain",
            "tire_dimensions",
            "transmission_name",
        ]
        if self.top_gear_ratio is not None:
            fields.append("top_gear_ratio")
        if self.final_drive_front is not None:
            fields.append("final_drive_front")
        if self.final_drive_rear is not None:
            fields.append("final_drive_rear")
        return tuple(fields)

    @property
    def order_reference_trust(self) -> VehicleCoverageClassification:
        """How far the order math can rest on this row: its tires and the driven ratios it has.

        A top gear without a final drive gives no engine order, so it does not count.
        """

        tires = self.tire_metadata
        confidences: list[VehicleFieldConfidence] = [
            tires.confidence if tires is not None else "unverified"
        ]
        if self.driven_final_drive_ratio is not None:
            confidences.append(self.order_reference_confidence("final_drive_ratio"))
            if self.top_gear_ratio is not None:
                confidences.append(self.order_reference_confidence("current_gear_ratio"))
        return _classify_confidences(tuple(confidences))

    @property
    def requires_manual_drivetrain_confirmation(self) -> bool:
        """Whether the driven final drive or the top gear is a weak value to confirm.

        Only the ratios the order checks depend on count, each at its own field
        confidence (``family_default`` or ``unverified`` is weak). A missing final
        drive or top gear is "couldn't test", not something to confirm. An EV row
        has no top gear (validator rule ``ev_top_gear``), so its reduction ratio
        (the final drive) alone decides. Saved cars follow the same rule in
        ``CarOrderReferenceStatus.requires_manual_confirmation``.
        """

        confidences: list[VehicleFieldConfidence] = []
        if self.top_gear_ratio is not None:
            confidences.append(self.order_reference_confidence("current_gear_ratio"))
        if self.driven_final_drive_ratio is not None:
            confidences.append(self.order_reference_confidence("final_drive_ratio"))
        return _classify_confidences(tuple(confidences)) != "trusted"
