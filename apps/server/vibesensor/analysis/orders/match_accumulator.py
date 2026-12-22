"""What matching one order hypothesis against a drive gathered, and its evidence."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

from vibesensor.analysis.constants import (
    ORDER_MIN_COVERAGE_DURATION_S,
    ORDER_MIN_COVERAGE_POINTS,
    ORDER_MIN_MATCH_DURATION_S,
    ORDER_MIN_MATCH_POINTS,
    ORDER_VARIABLE_MIN_CORRELATION,
    ORDER_VARIABLE_MIN_MATCHED_SPEED_BINS,
)
from vibesensor.analysis.math_utils import corr_abs_clamped
from vibesensor.domain.order_match import OrderMatchObservation, SensorOrderLevel

NO_WINDOWS: npt.NDArray[np.intp] = np.empty(0, dtype=np.intp)


@dataclass(frozen=True, slots=True)
class MatchedWindows:
    """A hypothesis's matched windows as columns, in window order.

    Each window's sample, its speed as recorded (NaN where the sample has
    none), the predicted and matched frequency, the match's relative error
    and amplitude, the window's floor, its sensor, phase and speed bin
    (indices into *locations*, *phases* and *speed_bins*, whose ``None`` is
    not moving) and whether it hears the order
    (``OrderMatchObservation.heard``). Columns, not an object per window:
    a hypothesis matches most of a drive's windows, and only a finding's
    become ``OrderMatchObservation``s (``observations``), with the time and
    speed of their sample from the drive's (*sample_t_s*, *sample_speed_kmh*,
    shared by every finding).
    """

    sample: npt.NDArray[np.intp]
    speed_kmh: npt.NDArray[np.float64]
    predicted_hz: npt.NDArray[np.float64]
    matched_hz: npt.NDArray[np.float64]
    rel_error: npt.NDArray[np.float64]
    amp: npt.NDArray[np.float64]
    floor: npt.NDArray[np.float64]
    location: npt.NDArray[np.intp]
    phase: npt.NDArray[np.intp]
    speed_bin: npt.NDArray[np.intp]
    heard: npt.NDArray[np.bool_]
    locations: Sequence[str]
    phases: Sequence[str | None]
    speed_bins: Sequence[str | None]
    sample_t_s: Sequence[float | None]
    sample_speed_kmh: Sequence[float | None]

    def __len__(self) -> int:
        return int(self.sample.size)

    def take(self, at: npt.NDArray[np.intp] | npt.NDArray[np.bool_]) -> MatchedWindows:
        """The windows *at* (positions or a mask), in order."""
        return MatchedWindows(
            self.sample[at],
            self.speed_kmh[at],
            self.predicted_hz[at],
            self.matched_hz[at],
            self.rel_error[at],
            self.amp[at],
            self.floor[at],
            self.location[at],
            self.phase[at],
            self.speed_bin[at],
            self.heard[at],
            self.locations,
            self.phases,
            self.speed_bins,
            self.sample_t_s,
            self.sample_speed_kmh,
        )

    def location_names(self) -> list[str]:
        """Each window's sensor location."""
        locations = self.locations
        return [locations[code] for code in self.location.tolist()]

    def observations(self) -> tuple[OrderMatchObservation, ...]:
        """The windows as ``OrderMatchObservation``s: a finding's matched points."""
        locations, phases = self.locations, self.phases
        t_s, speed_kmh = self.sample_t_s, self.sample_speed_kmh
        rows = zip(
            self.sample.tolist(),
            self.predicted_hz.tolist(),
            self.matched_hz.tolist(),
            self.rel_error.tolist(),
            self.amp.tolist(),
            self.location.tolist(),
            self.phase.tolist(),
            self.heard.tolist(),
            strict=True,
        )
        return tuple(
            OrderMatchObservation(
                predicted_hz,
                matched_hz,
                error,
                amp,
                locations[at],
                t_s[sample],
                speed_kmh[sample],
                phases[phase],
                heard,
            )
            for sample, predicted_hz, matched_hz, error, amp, at, phase, heard in rows
        )


@dataclass(frozen=True)
class OrderMatchAccumulator:
    """Accumulated statistics from matching one hypothesis across samples.

    Every match is classified once, while matching, as heard or not
    (``MatchedWindows.heard``), and the sensors that hear the order
    (``heard_locations``) are derived once from those verdicts. Every metric
    that weighs the order's evidence reads them; none re-filters the raw
    matches. See "Heard matches" in ``docs/order_tracking.md``.
    """

    possible: int
    matches: MatchedWindows
    ref_sources: set[str]
    possible_by_speed_bin: dict[str, int]
    matched_by_speed_bin: dict[str, int]
    possible_by_phase: dict[str, int]
    matched_by_phase: dict[str, int]
    possible_by_location: dict[str, int]
    matched_by_location: dict[str, int]
    has_phases: bool
    compliance: float
    heard_locations: frozenset[str] = frozenset()
    # How many sensors hear the order, graded (``_corroboration``).
    corroboration: float = 0.0
    # The windows the order could be looked for in: each one's sample and
    # sensor (an index into ``matches.locations``).
    possible_sample: npt.NDArray[np.intp] = field(default_factory=lambda: NO_WINDOWS)
    possible_location: npt.NDArray[np.intp] = field(default_factory=lambda: NO_WINDOWS)
    # The order's own level at each sensor whose spectra were kept, at the
    # speeds it is heard (``TrackedCells.sensor_levels``).
    sensor_levels: tuple[SensorOrderLevel, ...] = ()
    # The same over the braking windows only, for a finding put down to the brakes.
    braking_sensor_levels: tuple[SensorOrderLevel, ...] = ()
    # The heard sensors' match rate over the driving phases the order is
    # heard in, where it is not heard driving (``_phase_heard_rate``).
    phase_heard_rate: float | None = None
    # The phase labels whose match rate may rescue the order's
    # (``compute_effective_match_rate``): those of the driving phases its
    # tracked reads hear it in.
    rescue_phases: frozenset[str] = frozenset()

    @property
    def matched(self) -> int:
        return len(self.matches)

    @property
    def match_rate(self) -> float:
        """Global match rate (matched / possible)."""
        return self.matched / max(1, self.possible)

    @property
    def heard_match_rate(self) -> float:
        """Match rate over the sensors that hear the order (global when none does).

        Where it is not heard driving, the rate over the driving phases it is
        heard in (``phase_heard_rate``) where that is higher: an order heard
        only while braking is absent between the stops, while a wheel order
        near the floor, clear in a braking cell alone, still matches between
        them.
        """
        if not self.heard_locations:
            return self.match_rate
        possible = self._at_heard_locations(self.possible_by_location)
        rate = self._at_heard_locations(self.matched_by_location) / max(1, possible)
        return max(rate, self.phase_heard_rate or 0.0)

    @property
    def heard_share(self) -> float:
        """Share of the matches at the sensors that hear the order that are heard."""
        matched = self._at_heard_locations(self.matched_by_location)
        heard = int(np.count_nonzero(self.matches.heard))
        return heard / matched if matched else 0.0

    def _at_heard_locations(self, counts: dict[str, int]) -> int:
        return sum(counts.get(location, 0) for location in self.heard_locations)

    @property
    def evidence(self) -> MatchedWindows:
        """The heard matches; all matches when none is heard.

        The order's level, frequency error and tracking, and sample count come
        from these: floor-level matches say nothing about how strong an order is
        or how closely it follows its prediction. An order heard nowhere has
        nothing better than its floor-level matches.
        """
        heard = self.matches.heard
        return self.matches.take(heard) if heard.any() else self.matches

    @property
    def unique_match_locations(self) -> set[str]:
        """The sensors that hear the order; every sensor that matched it when none does.

        A sensor matching the order far below the one that hears it best (a
        fault's leak to the other end of its axle) does not compete for its
        location.
        """
        if self.heard_locations:
            return {location.strip() for location in self.heard_locations}
        locations = self.matches.locations
        return {
            (locations[code] or "").strip()
            for code in np.unique(self.matches.location).tolist()
            if locations[code]
        }

    def is_eligible(
        self,
        *,
        feature_interval_s: float | None = None,
        steady_speed: bool = False,
        min_coverage: int = ORDER_MIN_COVERAGE_POINTS,
        min_matched: int = ORDER_MIN_MATCH_POINTS,
    ) -> bool:
        """Whether this match has enough data to produce a finding.

        Its matches count as its evidence does (``evidence``): an order heard
        somewhere is matched where it is heard, not where road noise sat near
        its frequency.
        """
        heard = int(np.count_nonzero(self.matches.heard))
        evidence = heard or self.matched
        if self.possible < min_coverage or evidence < min_matched:
            return False
        if feature_interval_s is None or feature_interval_s <= 0:
            return True

        possible_duration_s = self.possible * feature_interval_s
        matched_duration_s = evidence * feature_interval_s
        if (
            possible_duration_s < ORDER_MIN_COVERAGE_DURATION_S
            or matched_duration_s < ORDER_MIN_MATCH_DURATION_S
        ):
            return False
        if steady_speed:
            return True

        matched_speed_bins = sum(1 for count in self.matched_by_speed_bin.values() if count > 0)
        if matched_speed_bins >= ORDER_VARIABLE_MIN_MATCHED_SPEED_BINS:
            return True
        corr = corr_abs_clamped(
            self.matches.predicted_hz.tolist(), self.matches.matched_hz.tolist()
        )
        return corr is not None and corr >= ORDER_VARIABLE_MIN_CORRELATION

    @property
    def matched_peaks(self) -> frozenset[tuple[int, float]]:
        """The spectral peaks this hypothesis matched, as ``(sample index, peak Hz)``."""
        return frozenset(
            zip(self.matches.sample.tolist(), self.matches.matched_hz.tolist(), strict=True)
        )
