"""Each sample's wheel, driveshaft and engine turning rate, from its speed and the car's ratios."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import numpy.typing as npt

from vibesensor.common.units import KMH_TO_MPS, SECONDS_PER_MINUTE
from vibesensor.domain.locations import wheel_axle

if TYPE_CHECKING:
    from vibesensor.analysis.drive_table import DriveTable
    from vibesensor.recording.run_schema import RunMetadata
    from vibesensor.recording.sample_columns import SampleColumns

# Engine RPM derived from vehicle speed, tire size and gear ratios: it moves in
# lockstep with the wheels, so it cannot tell an engine order from a wheel order.
ESTIMATED_RPM_SOURCE = "estimated_from_speed_and_ratios"


def measured_rpm(samples: DriveTable | SampleColumns) -> npt.NDArray[np.bool_]:
    """The samples with an engine RPM read from the car, 0 included, not estimated."""
    estimated = np.array(
        [source == ESTIMATED_RPM_SOURCE for source in samples.engine_rpm_sources], dtype=np.bool_
    )
    return ~np.isnan(samples.engine_rpm) & ~estimated[samples.engine_rpm_source_of]


def wheel_hz(table: DriveTable, context: RunMetadata) -> npt.NDArray[np.float64]:
    """Each sample's wheel rotational frequency on the effective tire (NaN where there is none)."""
    spec = context.order_reference_spec
    if spec is None:
        return np.full(table.size, np.nan)
    return _wheel_hz(table.speed_kmh, spec.tire_circumference_m)


def own_axle_wheel_hz(table: DriveTable, context: RunMetadata) -> npt.NDArray[np.float64]:
    """``wheel_hz``, where a wheel sensor's sample turns with the tires on its own axle.

    Staggered tires turn the front and rear wheels at different rates.
    """
    spec = context.order_reference_spec
    if spec is None:
        return np.full(table.size, np.nan)
    circumference_m = np.array(
        [
            spec.tire_setup.axle_tire_circumference_m(wheel_axle(location))
            for location, _name, _sensor_id in table.sensors
        ],
        dtype=np.float64,
    )
    return _wheel_hz(table.speed_kmh, circumference_m[table.sensor_of])


def driveshaft_hz(table: DriveTable, context: RunMetadata) -> npt.NDArray[np.float64]:
    """Each sample's driveshaft frequency at its own final drive, else the run's.

    NaN where there is none.
    """
    spec = context.order_reference_spec
    if spec is None:
        return np.full(table.size, np.nan)
    final_drive = np.where(
        np.isnan(table.final_drive_ratio), spec.final_drive_ratio, table.final_drive_ratio
    )
    with np.errstate(all="ignore"):
        hz = wheel_hz(table, context) * final_drive
    return np.where((final_drive > 0) & np.isfinite(hz), hz, np.nan)


@dataclass(frozen=True, slots=True)
class EngineRpm:
    """Each sample's engine RPM as the order analysis resolves it (``effective_engine_rpm``)."""

    # NaN where there is none.
    rpm: npt.NDArray[np.float64]
    # Which of them are estimated from the speed.
    estimated: npt.NDArray[np.bool_]
    # Where a plug-in hybrid's engine was off.
    off: npt.NDArray[np.bool_]


def effective_engine_rpm(table: DriveTable, context: RunMetadata) -> EngineRpm:
    """Each sample's measured or inferred engine RPM.

    A recorded RPM over 0 is taken as it is. A plug-in hybrid's measured 0 rpm
    is the engine off while it drives electrically: no engine order to
    estimate from speed. A combustion engine does not stop while the car
    moves, so there 0 rpm is a bad reading (an OBD glitch, ignition-off data)
    and the RPM is estimated as when none was measured: from the driveshaft's
    frequency at the sample's own gear ratio, else the run's.
    """
    measured = measured_rpm(table)
    recorded = table.engine_rpm > 0
    off = measured & ~recorded & (context.fuel_type == "PHEV")
    rpm = np.where(recorded, table.engine_rpm, np.nan)
    spec = context.order_reference_spec
    if spec is not None:
        gear = np.where(np.isnan(table.gear), spec.current_gear_ratio, table.gear)
        with np.errstate(all="ignore"):
            from_speed = driveshaft_hz(table, context) * gear * SECONDS_PER_MINUTE
        placed = ~recorded & ~off & np.isfinite(from_speed) & (from_speed > 0)
        rpm[placed] = from_speed[placed]
    return EngineRpm(rpm=rpm, estimated=~np.isnan(rpm) & ~(recorded & measured), off=off)


def _wheel_hz(
    speed_kmh: npt.NDArray[np.float64], tire_circumference_m: float | npt.NDArray[np.float64]
) -> npt.NDArray[np.float64]:
    """``wheel_hz_from_speed_kmh`` of each speed: the same values, NaN where it gives ``None``."""
    with np.errstate(all="ignore"):
        hz = speed_kmh * KMH_TO_MPS / tire_circumference_m
    placed = (np.asarray(tire_circumference_m) > 0) & (hz > 0) & np.isfinite(hz)
    return np.where(placed, hz, np.nan)
