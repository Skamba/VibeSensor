"""The order references a run used, where they came from, and what they let it test."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

import numpy as np

from vibesensor.analysis._reference_resolution import (
    ENGINE_OFF_RPM_SOURCE,
    ESTIMATED_RPM_SOURCE,
    effective_engine_rpm,
    tire_reference_from_context,
)
from vibesensor.analysis.constants import SPEED_COVERAGE_MIN_PCT
from vibesensor.analysis.speed_profile_helpers import run_speed_source, speed_typed_in
from vibesensor.domain.capture_readiness import CaptureCapabilities, capture_capabilities
from vibesensor.domain.car import ReferenceProvenance, reference_is_estimate, reference_provenance
from vibesensor.domain.engine_profile import (
    EngineOrder,
    EngineProfile,
    engine_orders,
    engine_profile_payload,
)
from vibesensor.recording.sample_columns import SampleColumns
from vibesensor.summary.diagnosis_contracts import (
    DriveLayoutValue,
    FinalDriveAxleValue,
    FuelTypeValue,
    OrderCodeValue,
    RpmSourceValue,
    TestConditions,
)

if TYPE_CHECKING:
    from vibesensor.analysis.drive_table import DriveTable
    from vibesensor.domain.tire_spec import AxleTireSetup
    from vibesensor.recording.run_schema import RunMetadata


MEASURED_RPM_EXCLUDED = frozenset({"", ESTIMATED_RPM_SOURCE, "missing"})


@dataclass(frozen=True, slots=True)
class RunReferences:
    """Reference data the order analysis used for this run, and where it came from."""

    tire_circumference_m: float | None
    # Each axle's tires; ``None`` without a tire reference.
    tire_setup: AxleTireSetup | None
    final_drive_ratio: float | None
    gear_ratio: float | None
    tire_provenance: ReferenceProvenance
    final_drive_provenance: ReferenceProvenance
    gear_ratio_provenance: ReferenceProvenance
    speed_source: str | None
    fuel_type: FuelTypeValue | None
    rpm_source: RpmSourceValue
    # Measured RPM shows the engine running for enough of the drive to test it.
    engine_ran: bool
    drive_layout: DriveLayoutValue | None
    final_drive_axle: FinalDriveAxleValue | None
    # Whether a propshaft drives the rear axle; ``None`` without a drive layout.
    propshaft: bool | None
    # Too little road speed to place any road-speed order (a live source that
    # dropped out for most of the drive): finding no match proves nothing.
    speed_missing: bool
    # The engine's layout and cylinders, and the orders the analysis tested for
    # it (none for an EV).
    engine_profile: EngineProfile | None
    engine_orders: tuple[EngineOrder, ...]

    @property
    def electric(self) -> bool:
        """A battery-electric car: no engine; the motor turns at the driveshaft order."""
        return self.fuel_type == "EV"

    @property
    def hybrid(self) -> bool:
        """A plug-in hybrid: the engine may be off while it drives electrically."""
        return self.fuel_type == "PHEV"

    @property
    def manual_speed(self) -> bool:
        """The speed was typed in by hand, not measured live (GPS/OBD-II)."""
        return speed_typed_in(self.speed_source)

    @property
    def estimated_final_drive(self) -> bool:
        return reference_is_estimate(self.final_drive_provenance)

    @property
    def estimated_top_gear(self) -> bool:
        return reference_is_estimate(self.gear_ratio_provenance)

    @property
    def capabilities(self) -> CaptureCapabilities:
        """What these references let the run test: the readiness rule, at the run's speed and RPM.

        RPM estimated from speed although the run has no top gear used the
        samples' own ratio (the car edited during the drive), a value the user
        gave, so the engine estimate rests on no library value.
        """
        top_gear = self.gear_ratio_provenance
        if top_gear == "missing" and self.rpm_source == "estimated_top_gear":
            top_gear = "user_confirmed"
        return capture_capabilities(
            tire=self.tire_provenance,
            final_drive=self.final_drive_provenance,
            top_gear=top_gear,
            fuel_type=self.fuel_type,
            manual_speed=self.manual_speed,
            rpm_measured=self.rpm_source == "measured",
        )


def run_references(
    metadata: RunMetadata,
    samples: SampleColumns,
    drive_table: DriveTable,
    *,
    speed_missing: bool,
) -> RunReferences:
    status = metadata.car.order_reference_status if metadata.car is not None else None
    tire = metadata.tire_circumference_m
    final_drive = _positive(metadata.final_drive_ratio)
    gear = _positive(metadata.current_gear_ratio)
    rpm_source, engine_ran = _rpm_readings(metadata, drive_table)
    spec = metadata.order_reference_spec
    return RunReferences(
        tire_circumference_m=tire,
        tire_setup=spec.tire_setup if spec is not None and spec.supports_wheel_reference else None,
        final_drive_ratio=final_drive,
        gear_ratio=gear,
        tire_provenance=reference_provenance(
            tire, status.tire_dimensions_confidence if status is not None else None
        ),
        final_drive_provenance=reference_provenance(
            final_drive, status.final_drive_ratio_confidence if status is not None else None
        ),
        gear_ratio_provenance=reference_provenance(
            gear, status.current_gear_ratio_confidence if status is not None else None
        ),
        speed_source=run_speed_source(samples),
        fuel_type=metadata.fuel_type,
        rpm_source=rpm_source,
        engine_ran=engine_ran,
        drive_layout=metadata.drive_layout,
        final_drive_axle=metadata.final_drive_axle,
        propshaft=metadata.propshaft,
        speed_missing=speed_missing,
        engine_profile=metadata.engine_profile,
        engine_orders=() if metadata.electric else engine_orders(metadata.engine_profile),
    )


def _positive(value: float | None) -> float | None:
    return value if value is not None and value > 0 else None


def _rpm_readings(metadata: RunMetadata, table: DriveTable) -> tuple[RpmSourceValue, bool]:
    """Where the engine RPM the analysis used came from, and whether the engine ran.

    Per sample as the order analysis resolves it (``effective_engine_rpm``): a
    plug-in hybrid's measured 0 rpm (engine off) counts as measured RPM; a
    combustion car's 0 rpm reading is a bad one, estimated from speed instead.
    """
    tire_circumference_m, _ = tire_reference_from_context(metadata)
    engine = effective_engine_rpm(table, metadata, tire_circumference_m)
    off = np.array([source == ENGINE_OFF_RPM_SOURCE for source in engine.sources], dtype=np.bool_)[
        engine.source_of
    ]
    excluded = np.array(
        [source.strip().lower() in MEASURED_RPM_EXCLUDED for source in engine.sources],
        dtype=np.bool_,
    )[engine.source_of]
    turning = ~off & engine.known & ~(engine.rpm <= 0)
    running = int(np.count_nonzero(turning & ~excluded))
    estimated = int(np.count_nonzero(turning & excluded))
    measured = int(np.count_nonzero(off)) + running
    engine_ran = bool(measured) and 100.0 * running / measured >= SPEED_COVERAGE_MIN_PCT
    if measured and measured >= estimated:
        return "measured", engine_ran
    return ("estimated_top_gear" if estimated else "none"), engine_ran


def conditions_payload(refs: RunReferences) -> TestConditions:
    return {
        "speed_source": refs.speed_source,
        "rpm_source": refs.rpm_source,
        "tire_circumference_m": refs.tire_circumference_m,
        "final_drive_ratio": refs.final_drive_ratio,
        "gear_ratio": refs.gear_ratio,
        "tire_provenance": refs.tire_provenance,
        "final_drive_provenance": refs.final_drive_provenance,
        "gear_ratio_provenance": refs.gear_ratio_provenance,
        "fuel_type": refs.fuel_type,
        "drive_layout": refs.drive_layout,
        "final_drive_axle": refs.final_drive_axle,
        "propshaft": refs.propshaft,
        "engine_profile": (
            engine_profile_payload(refs.engine_profile) if refs.engine_profile is not None else None
        ),
        "engine_orders": [
            {"code": cast(OrderCodeValue, order.code), "roles": list(order.roles)}
            for order in refs.engine_orders
        ],
    }
