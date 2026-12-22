"""Where the fault sits: the zone, the axle comparison and the driveline parts to check."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from vibesensor.analysis.diagnosis.references import RunReferences
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.domain.locations import WHEEL_LOCATION_CODES, location_code_for_label
from vibesensor.summary.diagnosis_contracts import DrivelinePart, LocationAmplitudeRow

_ALL_WHEELS_MIN_CORNERS = 3

_DRIVELINE_ZONE_CODES = frozenset({"driveshaft_tunnel", "transmission"})


def _axle(code: str) -> str:
    return code.split("_", 1)[0]


def _axle_zone(codes: Iterable[str]) -> str | None:
    axles = {_axle(code) for code in codes if code in WHEEL_LOCATION_CODES}
    return f"{axles.pop()}_axle" if len(axles) == 1 else None


def wheel_sensors(locations: Iterable[str]) -> frozenset[str]:
    """The wheel corners the run had a sensor at, from its location rows."""
    codes = {location_code_for_label(label) for label in locations}
    return frozenset(code for code in codes if code in WHEEL_LOCATION_CODES)


def _axles_compared(wheels: frozenset[str]) -> bool:
    """The run had wheel sensors on both axles."""
    return len({_axle(code) for code in wheels}) == 2


def fault_zone(
    candidate: Finding,
    rows: Sequence[LocationAmplitudeRow],
    refs: RunReferences,
    wheels: frozenset[str],
) -> str | None:
    """Map the diagnosed source and its evidence to a corner or a car zone.

    A corner is named only when the run had sensors at two or more wheels to
    compare, and an axle only when they were on both axles: one wheel sensor
    feels a fault at any corner, strongest where it sits.
    """
    source = candidate.suspected_source
    if source is VibrationSource.ENGINE:
        return "engine_bay"
    axles_compared = _axles_compared(wheels)
    top_codes = [
        code
        for row in rows
        if row["amplitude_mg"] is not None
        and (row["ratio_to_strongest"] or 0.0) >= 1 / 1.5
        and (code := location_code_for_label(row["location"])) is not None
    ]
    if source is VibrationSource.BRAKES:
        # Judder comes from an axle's brake discs, felt through the steering
        # (front) or the seat and pedal (rear): the axle the wheel sensors near
        # the top share, else the strongest wheel sensor's axle.
        if not axles_compared:
            return None
        top_wheels = [code for code in top_codes if code in WHEEL_LOCATION_CODES]
        return _axle_zone(top_wheels) or (_axle_zone(top_wheels[:1]) if top_wheels else None)
    if source is VibrationSource.DRIVELINE:
        if top_codes and top_codes[0] in _DRIVELINE_ZONE_CODES:
            return top_codes[0]
        # Without wheel sensors on both axles, where the drive layout puts the shaft.
        axle = _axle_zone(top_codes) if axles_compared else None
        return axle or _no_propshaft_axle_zone(refs) or "driveshaft_tunnel"
    if source is VibrationSource.WHEEL_TIRE:
        return _wheel_zone(candidate, top_codes, wheels)
    return top_codes[0] if top_codes else None


def _wheel_zone(candidate: Finding, top_codes: list[str], wheels: frozenset[str]) -> str | None:
    """A wheel fault's corner, else its axle or where it was felt (*top_codes*, strongest first)."""
    strongest = top_codes[0] if top_codes else None
    if len(wheels) < 2:
        # No corner to name: where it was felt, unless that is the wheel sensor.
        return None if strongest in WHEEL_LOCATION_CODES else strongest
    if not candidate.weak_spatial_separation:
        # A clearly dominant corner names the zone, as it names the location:
        # the per-location medians over the whole drive dilute a fault that was
        # only there for part of it.
        location = (
            candidate.location.strongest_location if candidate.location is not None else None
        ) or candidate.strongest_location
        code = location_code_for_label(location) if location else None
        if code in WHEEL_LOCATION_CODES:
            return code
    top_wheels = [code for code in top_codes if code in WHEEL_LOCATION_CODES]
    if len(top_wheels) >= _ALL_WHEELS_MIN_CORNERS:
        return "all_wheels"
    if len(top_wheels) == 1:
        # The only wheel sensor near the top names its corner, not its axle.
        return top_wheels[0]
    return _axle_zone(top_wheels) or strongest


def spread(candidate: Finding, zone: str | None, wheels: frozenset[str]) -> bool:
    """Felt about as strongly at several sensors, so no location stands out.

    Brake judder names an axle: spread over its two wheels is expected, and
    without wheel sensors on both axles none can be named. An engine or
    driveline order is placed by its rhythm, not its location.
    """
    source = candidate.suspected_source
    if source is VibrationSource.BRAKES:
        return zone is None and _axles_compared(wheels)
    return (
        source not in (VibrationSource.ENGINE, VibrationSource.DRIVELINE)
        and candidate.weak_spatial_separation
    )


def _no_propshaft_axle_zone(refs: RunReferences) -> str | None:
    """Where a driveline order no axle dominates comes from on a car without a propshaft.

    On an engined car without a propshaft (front-wheel drive, or an e-AWD hybrid)
    the order is the final drive's, on its axle; there is no tunnel shaft to blame.
    An EV's motor order keeps the tunnel (its drive unit).
    """
    if refs.electric or refs.propshaft is not False or refs.final_drive_axle is None:
        return None
    return f"{refs.final_drive_axle}_axle"


def driveline_parts(
    candidate: Finding | None, zone: str | None, refs: RunReferences
) -> list[DrivelinePart]:
    """The driveline parts a driveline-order fault points to, the likelier first.

    Without a propshaft only the front axle's drive turns at the order; a
    rear-wheel-drive car's is the propshaft and rear axle. An all-wheel-drive car
    has both: the axle the sensors point to comes first. An EV's motor is the
    driveline order, and without a layout the parts are not known.
    """
    if (
        candidate is None
        or candidate.suspected_source is not VibrationSource.DRIVELINE
        or refs.electric
        or refs.propshaft is None
    ):
        return []
    if refs.propshaft is False:
        return ["front_drive"]
    if refs.drive_layout == "RWD":
        return ["propshaft_rear"]
    if zone == "front_axle":
        return ["front_drive", "propshaft_rear"]
    return ["propshaft_rear", "front_drive"]
