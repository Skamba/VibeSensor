"""Which sensor a matched order is strongest at, and how clearly."""

from __future__ import annotations

from collections.abc import Set
from dataclasses import dataclass, replace
from math import ceil, floor
from typing import TYPE_CHECKING

import numpy as np
import numpy.typing as npt

from vibesensor.analysis.constants import MULTI_SENSOR_CORROBORATION_DB
from vibesensor.analysis.math_utils import weighted_percentile
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.domain.location_hotspot import LocationHotspot
from vibesensor.domain.locations import has_any_wheel_location, is_wheel_location

if TYPE_CHECKING:
    from vibesensor.analysis.orders.match_accumulator import MatchedWindows

__all__ = ["NEAR_TIE_DOMINANCE_THRESHOLD", "OrderLocation", "locate_order"]

NEAR_TIE_DOMINANCE_THRESHOLD = 1.15
QUIET_SECOND_DOMINANCE = 10.0
_CORROBORATION_AMP_MULTIPLIER = pow(10.0, MULTI_SENSOR_CORROBORATION_DB / 20.0)


@dataclass(frozen=True, slots=True)
class OrderLocation:
    """Where an order is strongest, in the speed bin that holds most of its amplitude."""

    # Its alternatives name the second sensor (both, where the two nearly tie).
    hotspot: LocationHotspot
    mean_amp: float
    total_samples: int
    speed_range: str
    # A wheel order that no wheel sensor hears.
    no_wheel_sensors: bool
    # The dominance under which the hotspot counts as weakly separated.
    weak_spatial_threshold: float

    @property
    def display_location(self) -> str:
        """The strongest location, or both of a near tie."""
        if self.hotspot.ambiguous:
            return "ambiguous location: " + " / ".join(self.hotspot.alternative_locations)
        return self.hotspot.strongest_location


def locate_order(
    matches: MatchedWindows,
    *,
    speed_bin: str | None = None,
    connected_locations: Set[str] = frozenset(),
    suspected_source: str | None = None,
    quiet_locations: Set[str] = frozenset(),
) -> OrderLocation | None:
    """Where the matched order is strongest, over the drive or in one *speed_bin*.

    Each speed bin is scored on its own, and the one holding the most order
    amplitude (mean amplitude x matches) names the location: a short stretch
    at speeds the rest of the drive did not reach must not name it over the
    bins that hold most of the evidence. *quiet_locations* are the sensors
    read at the order's line that do not hear it: they rank below every
    sensor that does, with no amplitude.
    """
    rows_by_bin = _rows_by_speed_bin(matches, speed_bin)
    located = [
        location
        for label, rows in rows_by_bin.items()
        if (
            location := _locate_in_bin(
                label,
                matches,
                rows,
                connected_locations=connected_locations,
                prefer_wheel=suspected_source == VibrationSource.WHEEL_TIRE,
                quiet_locations=quiet_locations,
            )
        )
        is not None
    ]
    if not located:
        return None
    best = max(located, key=lambda location: location.mean_amp * location.total_samples)
    speed_range = _speed_window_label(
        matches, np.concatenate(list(rows_by_bin.values())), best.hotspot.strongest_location
    )
    return replace(best, speed_range=speed_range) if speed_range else best


def _rows_by_speed_bin(
    matches: MatchedWindows, only_bin: str | None
) -> dict[str, npt.NDArray[np.intp]]:
    """Each speed bin's matches (positions in *matches*), the bins as they first come.

    A match at no amplitude (a quiet sensor's, ``scoring._at_tracked_levels``)
    is kept: it counts its sensor among those the order matched in its bin. A
    match while not moving or at a negative amplitude is not.
    """
    usable_bin = np.array(
        [
            label is not None and (only_bin is None or label == only_bin)
            for label in matches.speed_bins
        ],
        dtype=np.bool_,
    )
    kept = np.flatnonzero(usable_bin[matches.speed_bin] & ~(matches.amp < 0))
    speed_bin = matches.speed_bin[kept]
    codes, first = np.unique(speed_bin, return_index=True)
    return {
        str(matches.speed_bins[code]): kept[speed_bin == code]
        for code in codes[np.argsort(first, kind="stable")].tolist()
    }


def _corroborating_sensors(
    location: npt.NDArray[np.intp], matched_hz: npt.NDArray[np.float64]
) -> npt.NDArray[np.intp]:
    """How many sensors match each match's frequency: its own and every other one with a peak near.

    A peer is near within 3 % (0.75 Hz at least): another sensor's match at
    its nearest frequency either side. A match at no frequency is its own alone.
    """
    corroborated = np.ones(location.size, dtype=np.intp)
    at_hz = matched_hz > 0
    tolerance_hz = np.maximum(0.75, matched_hz * 0.03)
    for peer in np.unique(location[at_hz]).tolist():
        peer_hz = np.sort(matched_hz[at_hz & (location == peer)])
        above = np.searchsorted(peer_hz, matched_hz, side="left")
        nearest_above = peer_hz[np.minimum(above, peer_hz.size - 1)]
        nearest_below = peer_hz[np.maximum(above - 1, 0)]
        near = ((above < peer_hz.size) & (np.abs(nearest_above - matched_hz) <= tolerance_hz)) | (
            (above > 0) & (np.abs(nearest_below - matched_hz) <= tolerance_hz)
        )
        corroborated += at_hz & (location != peer) & near
    return corroborated


def _ranked_locations(
    matches: MatchedWindows, rows: npt.NDArray[np.intp]
) -> list[tuple[str, float, int]]:
    """The sensors by mean scored amplitude over the matches *rows*, with their match counts.

    A match weighs less the further it is off the predicted frequency, and
    more where another sensor's peak corroborates it.
    """
    amp = matches.amp[rows]
    rel_error = matches.rel_error[rows]
    location = matches.location[rows]
    corroborated = _corroborating_sensors(location, matches.matched_hz[rows])
    quality_weight = np.where(
        rel_error >= 0, np.maximum(0.0, np.minimum(1.0, 1.0 - rel_error)), 1.0
    )
    corroboration_weight = np.where(corroborated >= 2, _CORROBORATION_AMP_MULTIPLIER, 1.0)
    # A match at no amplitude counts only among the sensors matched.
    scored = ~(amp <= 0)
    score = (amp * quality_weight * corroboration_weight)[scored]
    scored_location = location[scored]
    codes, first = np.unique(scored_location, return_index=True)
    ranked: list[tuple[str, float, int]] = []
    for code in codes[np.argsort(first, kind="stable")].tolist():
        scores = score[scored_location == code].tolist()
        ranked.append((matches.locations[code], sum(scores) / len(scores), len(scores)))
    ranked.sort(key=lambda item: item[1], reverse=True)
    return ranked


def _locate_in_bin(
    bin_label: str,
    matches: MatchedWindows,
    rows: npt.NDArray[np.intp],
    *,
    connected_locations: Set[str],
    prefer_wheel: bool,
    quiet_locations: Set[str],
) -> OrderLocation | None:
    """Where the matches *rows* of one speed bin are strongest; None where none has an amplitude."""
    scored = _ranked_locations(matches, rows)
    if not scored:
        return None
    ranked = [(location, amp) for location, amp, _count in scored]
    heard = {location for location, _amp in ranked}
    ranked += [(location, 0.0) for location in sorted(quiet_locations - heard)]
    ranked = [item for item in ranked if item[0] in connected_locations] or ranked
    if prefer_wheel:
        ranked = _wheels_first(ranked)

    top_location, top_amp = ranked[0]
    second_location, second_amp = ranked[1] if len(ranked) > 1 else (None, top_amp)
    if second_amp > 0:
        dominance = top_amp / second_amp
    else:
        dominance = QUIET_SECOND_DOMINANCE if top_amp > 0 and second_location else 1.0
    ambiguous = second_location is not None and dominance < NEAR_TIE_DOMINANCE_THRESHOLD
    no_wheel_sensors = prefer_wheel and not has_any_wheel_location(
        location for location, amp in ranked if amp > 0
    )
    # The sensors compared: those the order matched in this bin, quiet or not.
    # A quiet sensor with no match here is only the quieter second, not one
    # more sensor the order could be spread over.
    matched_locations = {
        matches.locations[code] for code in np.unique(matches.location[rows]).tolist()
    }
    location_count = max(
        sum(location in matched_locations for location, _amp in ranked), min(2, len(ranked))
    )
    total_samples = sum(count for _location, _amp, count in scored)
    confidence = LocationHotspot.compute_confidence(
        dominance_ratio=dominance, location_count=location_count, total_samples=total_samples
    )
    weak_spatial_threshold = LocationHotspot.weak_spatial_threshold(location_count)
    alternatives = (second_location,) if second_location is not None else ()
    return OrderLocation(
        hotspot=LocationHotspot(
            strongest_location=top_location,
            dominance_ratio=dominance,
            localization_confidence=min(confidence, 0.30) if no_wheel_sensors else confidence,
            weak_spatial_separation=dominance < weak_spatial_threshold or no_wheel_sensors,
            ambiguous=ambiguous,
            alternative_locations=(top_location, *alternatives) if ambiguous else alternatives,
            location_count=1 + len(alternatives),
        ),
        mean_amp=top_amp,
        total_samples=total_samples,
        speed_range=bin_label,
        no_wheel_sensors=no_wheel_sensors,
        weak_spatial_threshold=weak_spatial_threshold,
    )


def _wheels_first(ranked: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """The wheel sensors of *ranked* alone, where one of them hears the order."""
    wheels = [item for item in ranked if is_wheel_location(item[0])]
    # Quiet wheels alone do not place it.
    if not any(amp > 0 for _location, amp in wheels):
        return ranked
    if len(wheels) > 1:
        return wheels
    # A lone wheel sensor is still compared with the strongest other sensor.
    others = [item for item in ranked if not is_wheel_location(item[0])]
    return wheels + others[:1]


def _speed_window_label(
    matches: MatchedWindows, rows: npt.NDArray[np.intp], location: str
) -> str | None:
    """The speeds (10th to 90th percentile by amplitude) of the matches *rows* at *location*."""
    loud = rows[matches.amp[rows] > 0]
    at_location = np.array([name == location for name in matches.locations], dtype=np.bool_)
    pairs = loud[at_location[matches.location[loud]]]
    # A location that never hears it (every sensor quiet) takes them all.
    if not pairs.size:
        pairs = loud
    moving = [
        (speed, amp)
        for speed, amp in zip(
            matches.speed_kmh[pairs].tolist(), matches.amp[pairs].tolist(), strict=True
        )
        if speed > 0
    ]
    p10 = weighted_percentile(moving, 0.10)
    p90 = weighted_percentile(moving, 0.90)
    if p10 is None or p90 is None:
        return None
    low, high = floor(p10), ceil(p90)
    return f"{low} km/h" if low == high else f"{low}-{high} km/h"
