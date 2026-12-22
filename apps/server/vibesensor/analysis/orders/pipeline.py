"""Test a drive for every rotation order and state the ones it holds as findings."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
import numpy.typing as npt

from vibesensor.analysis._reference_resolution import (
    ESTIMATED_RPM_SOURCE,
    NOT_MEASURED_RPM_SOURCES,
)
from vibesensor.analysis._sensor_locations import locations_connected_throughout_run
from vibesensor.analysis.constants import (
    MIN_ORDER_TRACKING_SLOPE,
    ORDER_MIN_CONFIDENCE,
)
from vibesensor.analysis.drive_table import DriveTable
from vibesensor.analysis.orders.brake_attribution import as_brake_finding, only_while_braking
from vibesensor.analysis.orders.fixed_tones import (
    fixed_tones,
    ringing_tones,
    without_fixed_tones,
)
from vibesensor.analysis.orders.heuristics import suppress_engine_aliases
from vibesensor.analysis.orders.match_accumulator import OrderMatchAccumulator
from vibesensor.analysis.orders.match_rate import (
    compute_effective_match_rate,
    order_min_match_rate,
)
from vibesensor.analysis.orders.matching import (
    match_samples_for_hypothesis,
    matched_peaks_for_hypothesis,
)
from vibesensor.analysis.orders.order_line import fft_bin_hz, is_harmonic_of
from vibesensor.analysis.orders.physics import (
    WHEEL_HARMONIC_HYPOTHESES,
    OrderHypothesis,
    ReferenceColumns,
    order_hypotheses,
    reference_columns,
)
from vibesensor.analysis.orders.scoring import (
    OrderScoringContext,
    score_order_finding,
)
from vibesensor.analysis.orders.settings import ORDER_CONFIDENCE_SETTINGS
from vibesensor.analysis.orders.tracking import frequency_tracking_slope, window_duration_s
from vibesensor.analysis.orders.windows import drive_facts, peak_table
from vibesensor.analysis.run_data_preparation import PreparedRunData
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.domain.order_match import trend_moves
from vibesensor.dsp.fixed_tones import RingingTone
from vibesensor.dsp.order_bands import ORDER_TOLERANCE_REL
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sample_columns import SampleColumns

# Maximum dominance ratio for splitting a finding into per-location findings.
# A ratio of 2.0 means the secondary location must be at least 50% as strong.
_MULTI_LOCATION_SPLIT_DOMINANCE = 2.0
# Floor for dominance ratio when computing the secondary-location confidence
# scale factor. Prevents division by values at or below 1.0.
_MIN_DOMINANCE_FOR_SCALE = 1.01
# The sources whose orders are placed from the road speed.
_ROAD_SPEED_SOURCES = (VibrationSource.WHEEL_TIRE, VibrationSource.DRIVELINE)


def _shared_fraction(
    peaks: frozenset[tuple[int, float]],
    other: frozenset[tuple[int, float]],
) -> float:
    return len(peaks & other) / len(peaks) if peaks else 0.0


def _rpm_measured(table: DriveTable) -> npt.NDArray[np.bool_]:
    """The samples carrying a measured engine RPM (an engine order is placed from it)."""
    measured_source = np.array(
        [
            source.strip().lower() not in NOT_MEASURED_RPM_SOURCES
            for source in table.engine_rpm_sources
        ],
        dtype=np.bool_,
    )
    return (
        table.has_engine_rpm & (table.engine_rpm > 0) & measured_source[table.engine_rpm_source_of]
    )


def _measured_rpm(match: OrderMatchAccumulator) -> bool:
    """The engine order was placed from measured RPM, never from an estimate."""
    sources = match.ref_sources - {"missing"}
    return bool(sources) and ESTIMATED_RPM_SOURCE not in sources


def _rides_on(match: OrderMatchAccumulator, others: Sequence[OrderMatchAccumulator]) -> bool:
    """An order heard mostly where other orders' peaks already were, which went on without it.

    In a gear that puts an engine order near a wheel or propshaft order (a
    direct 1:1 gear, a six's E3 on P2 in a long top gear) the one order's window
    holds the other's tone. With measured RPM the two are told apart through
    the gear changes: when most of this order's matches have one of *others*'
    peaks inside its own window, and *others* went on through gears where this
    order did not follow, this order is their tone passing by, not a fault of
    its own.
    """
    windows = match.matches
    if not others or not len(windows):
        return False
    on_others = np.zeros(len(windows), dtype=np.bool_)
    others_on_match = others_points = 0
    for other in others:
        _common, at, other_at = np.intersect1d(
            windows.sample, other.matches.sample, assume_unique=True, return_indices=True
        )
        predicted_hz = windows.predicted_hz[at]
        shared = at[
            np.abs(other.matches.matched_hz[other_at] - predicted_hz)
            <= predicted_hz * ORDER_TOLERANCE_REL
        ]
        on_others[shared] = True
        others_on_match += int(shared.size)
        others_points += len(other.matches)
    fraction = ORDER_CONFIDENCE_SETTINGS.wheel_alias_shared_peak_fraction
    return (
        int(np.count_nonzero(on_others)) / len(windows) >= fraction
        and others_on_match / others_points < fraction
    )


def _rides_on_another_order(
    hypothesis: OrderHypothesis,
    match: OrderMatchAccumulator,
    measured_engines: Sequence[OrderMatchAccumulator],
    road_orders: Sequence[OrderMatchAccumulator],
) -> bool:
    """With measured RPM, a road-speed order riding on an engine order, or the other way round."""
    if hypothesis.suspected_source in _ROAD_SPEED_SOURCES:
        return _rides_on(match, measured_engines)
    if hypothesis.suspected_source is VibrationSource.ENGINE and _measured_rpm(match):
        return _rides_on(match, road_orders)
    return False


@dataclass(frozen=True, slots=True)
class _Candidate:
    """An order the drive holds enough of to be a finding."""

    hypothesis: OrderHypothesis
    match: OrderMatchAccumulator
    finding: Finding
    # The share of its matched peaks a wheel order matched too.
    wheel_shared_fraction: float

    @property
    def source(self) -> VibrationSource:
        return self.hypothesis.suspected_source

    @property
    def on_wheel_peaks(self) -> bool:
        return (
            self.wheel_shared_fraction >= ORDER_CONFIDENCE_SETTINGS.wheel_alias_shared_peak_fraction
        )


def _split_multi_location_findings(findings: Sequence[Finding]) -> list[Finding]:
    """*findings*, and a wheel order's second corner where it is nearly as strong as the first.

    The second corner's finding comes under a dominance of
    ``_MULTI_LOCATION_SPLIT_DOMINANCE``, its confidence and ranking scaled by
    ``1 / dominance`` so it ranks below the first. A near tie (an ambiguous
    hotspot) is not split: its finding already names both corners.
    """
    result = list(findings)
    for finding in findings:
        hotspot = finding.location
        dominance = finding.dominance_ratio
        if (
            finding.suspected_source is not VibrationSource.WHEEL_TIRE
            or hotspot is None
            or hotspot.ambiguous
            or dominance is None
            or dominance >= _MULTI_LOCATION_SPLIT_DOMINANCE
        ):
            continue
        scale = 1.0 / max(dominance, _MIN_DOMINANCE_FOR_SCALE)
        result += [
            replace(
                finding,
                strongest_location=location,
                confidence=finding.effective_confidence * scale,
                ranking_score=finding.ranking_score * scale,
                location=replace(hotspot, strongest_location=location, alternative_locations=()),
            )
            for location in hotspot.alternative_locations
        ]
    return result


class OrderAnalysisSession:
    """Coordinates hypothesis testing across samples to produce order findings."""

    def __init__(
        self,
        *,
        context: RunMetadata,
        samples: SampleColumns,
        # The same samples as a drive table, and their driving phases.
        table: DriveTable,
        per_sample_phases: Sequence[DrivingPhase],
        # The speeds and steadiness of the whole run.
        prepared: PreparedRunData,
        tire_circumference_m: float | None,
        engine_ref_sufficient: bool,
    ) -> None:
        self._context = context
        self._samples = samples
        self._table = table
        self._per_sample_phases = per_sample_phases
        self._prepared = prepared
        self._tire_circumference_m = tire_circumference_m if prepared.speed_sufficient else None
        self._engine_ref_sufficient = engine_ref_sufficient
        self._connected_locations = locations_connected_throughout_run(samples)
        moving = table.timed & table.has_speed & (table.speed_kmh > 0)
        self._speed_moves = trend_moves(
            zip(table.t_s[moving].tolist(), table.speed_kmh[moving].tolist(), strict=True)
        )
        self._facts = drive_facts(table, context, per_sample_phases)
        self._references: dict[str, ReferenceColumns] = {}
        # A hypothesis placed from the speed is matched without the sensors'
        # fixed-frequency tones; an engine order placed from measured RPM may
        # ring steadily while the speed changes, so it keeps every peak.
        tones = fixed_tones(table)
        road_peaks = without_fixed_tones(table, tones)
        rpm_measured = _rpm_measured(table)
        self._speed_following_peaks = {
            "road": peak_table(table, road_peaks),
            "engine": peak_table(table, road_peaks | rpm_measured[table.peak_row]),
        }
        # The order-tracked reads skip only the tones that ring as a line.
        ringing = ringing_tones(table, tones, window_duration_s(self._context))
        self._speed_following_tones: dict[str, list[tuple[RingingTone, ...]]] = {
            "road": ringing,
            "engine": [
                () if measured else sample_tones
                for measured, sample_tones in zip(rpm_measured.tolist(), ringing, strict=True)
            ],
        }

    def analyze(self) -> list[Finding]:
        """Run all hypothesis tests and return suppressed, ranked findings."""
        if not self._context.raw_sample_rate_hz or self._context.raw_sample_rate_hz <= 0:
            return []

        candidates = self._candidates(
            [
                (hypothesis, self._match_hypothesis(hypothesis))
                for hypothesis in order_hypotheses(self._context.engine_profile)
                if self._should_test(hypothesis)
            ]
        )
        measured_engines = [
            candidate.match
            for candidate in candidates
            if candidate.source is VibrationSource.ENGINE and _measured_rpm(candidate.match)
        ]
        road_orders = [
            candidate.match for candidate in candidates if candidate.source in _ROAD_SPEED_SOURCES
        ]
        findings = [
            candidate.finding
            for candidate in candidates
            # A driveline order turns locked to the wheel's rhythm; with its
            # peaks the wheel's own comb, nothing of it is its own.
            if not (candidate.source is VibrationSource.DRIVELINE and candidate.on_wheel_peaks)
            and not _rides_on_another_order(
                candidate.hypothesis, candidate.match, measured_engines, road_orders
            )
        ]
        return suppress_engine_aliases(
            _split_multi_location_findings(findings),
            wheel_locked_engine_keys=frozenset(
                candidate.hypothesis.key
                for candidate in candidates
                if candidate.source is VibrationSource.ENGINE
                and candidate.on_wheel_peaks
                and candidate.match.ref_sources == {ESTIMATED_RPM_SOURCE}
            ),
            min_confidence=ORDER_MIN_CONFIDENCE,
        )

    def _candidates(
        self, matches: Sequence[tuple[OrderHypothesis, OrderMatchAccumulator]]
    ) -> list[_Candidate]:
        """The matched orders with enough evidence, each with how much of it is a wheel order's."""
        wheel_peaks = frozenset().union(
            *(
                match.matched_peaks
                for hypothesis, match in matches
                if hypothesis.suspected_source is VibrationSource.WHEEL_TIRE
            )
        )
        # A tyre's higher orders count against a driveline order and an engine
        # order placed by top-gear RPM, both locked to the wheel's rhythm. An
        # engine order on measured RPM leaves the comb in any other gear, and a
        # four-stroke's half order can turn once per wheel turn, so a comb of
        # its own orders is judged on that evidence and the neutral coast-down.
        comb_peaks = wheel_peaks | self._wheel_harmonic_peaks(matches)
        candidates: list[_Candidate] = []
        for hypothesis, match in matches:
            source = hypothesis.suspected_source
            shared_fraction = 0.0
            if source is not VibrationSource.WHEEL_TIRE:
                measured_engine = source is VibrationSource.ENGINE and _measured_rpm(match)
                shared_fraction = _shared_fraction(
                    match.matched_peaks, wheel_peaks if measured_engine else comb_peaks
                )
            finding = self._evaluate_hypothesis(
                hypothesis, match, wheel_shared_fraction=shared_fraction
            )
            if finding is not None:
                candidates.append(_Candidate(hypothesis, match, finding, shared_fraction))
        return candidates

    def _wheel_harmonic_peaks(
        self, matches: Sequence[tuple[OrderHypothesis, OrderMatchAccumulator]]
    ) -> frozenset[tuple[int, float]]:
        """The peaks on harmonics of the wheel's first order where that is heard.

        A tyre that shakes at its higher orders shakes at its first too, and
        they sit at exact multiples of the first order's peak in the same
        spectrum; a driveline fault near one of them does neither. (T2 cannot
        stand in for T1: an engine's E1 can run at twice the wheel's rhythm.)
        """
        fundamentals = next(
            (match.matches for hypothesis, match in matches if hypothesis.key == "wheel_1x"), None
        )
        if fundamentals is None or not fundamentals.heard.any():
            return frozenset()
        fundamentals = fundamentals.take(fundamentals.heard)
        bin_hz = fft_bin_hz(self._context)
        peaks: set[tuple[int, float]] = set()
        for hypothesis in WHEEL_HARMONIC_HYPOTHESES:
            sample, peak_hz = matched_peaks_for_hypothesis(
                self._speed_following_peaks["road"],
                self._speed_following_tones["road"],
                hypothesis,
                self._context,
                self._reference_hz(hypothesis.order_label_base),
                self._facts,
            )
            common, at, fundamental_at = np.intersect1d(
                sample, fundamentals.sample, assume_unique=True, return_indices=True
            )
            harmonic = is_harmonic_of(
                peak_hz[at],
                fundamentals.matched_hz[fundamental_at],
                int(hypothesis.order),
                bin_hz,
            )
            peaks.update(
                zip(common[harmonic].tolist(), peak_hz[at][harmonic].tolist(), strict=True)
            )
        return frozenset(peaks)

    def _should_test(self, hypothesis: OrderHypothesis) -> bool:
        """Whether to test this hypothesis given available references."""
        if hypothesis.suspected_source is VibrationSource.ENGINE:
            return self._engine_ref_sufficient
        if not self._prepared.speed_sufficient:
            return False
        if self._tire_circumference_m is not None and self._tire_circumference_m > 0:
            return True
        spec = self._context.order_reference_spec
        if spec is None:
            return False
        if hypothesis.suspected_source is VibrationSource.WHEEL_TIRE:
            return spec.supports_wheel_reference
        return spec.supports_driveshaft_reference

    def _match_hypothesis(self, hypothesis: OrderHypothesis) -> OrderMatchAccumulator:
        engine = hypothesis.suspected_source is VibrationSource.ENGINE
        return match_samples_for_hypothesis(
            self._speed_following_peaks["engine" if engine else "road"],
            self._speed_following_tones["engine" if engine else "road"],
            hypothesis,
            self._context,
            self._reference_hz(hypothesis.order_label_base),
            self._facts,
            has_phases=True,
        )

    def _reference_hz(self, order_label_base: str) -> ReferenceColumns:
        """Each sample's ``reference_columns`` for the orders of one rotation, worked out once."""
        references = self._references.get(order_label_base)
        if references is None:
            references = reference_columns(
                order_label_base, self._table, self._context, self._tire_circumference_m
            )
            self._references[order_label_base] = references
        return references

    def _evaluate_hypothesis(
        self,
        hypothesis: OrderHypothesis,
        match: OrderMatchAccumulator,
        *,
        wheel_shared_fraction: float,
    ) -> Finding | None:
        """The finding of one matched hypothesis, if it holds enough evidence.

        *wheel_shared_fraction* is the share of an engine or driveline order's
        matched peaks a wheel order matched too: from half, its frequency cannot
        tell it apart from that wheel order.
        """
        if not match.is_eligible(
            feature_interval_s=self._context.feature_interval_s,
            steady_speed=self._prepared.speed_stats["steady_speed"],
        ):
            return None

        min_match_rate = order_min_match_rate(self._prepared.speed_constancy)

        effective_match_rate, focused_speed_band, per_location_dominant = (
            compute_effective_match_rate(
                match.heard_match_rate,
                min_match_rate,
                match.possible_by_speed_bin,
                match.matched_by_speed_bin,
                match.possible_by_location,
                match.matched_by_location,
                {
                    phase: count
                    for phase, count in match.possible_by_phase.items()
                    if phase in match.rescue_phases
                },
                match.matched_by_phase,
            )
        )
        if effective_match_rate < min_match_rate:
            return None
        slope = (
            frequency_tracking_slope(match.evidence.predicted_hz, match.evidence.matched_hz)
            if self._speed_moves
            else None
        )
        if slope is not None and slope < MIN_ORDER_TRACKING_SLOPE:
            # The matches sit on a fixed-frequency tone the prediction swept
            # past; that tone stays a (persistent) peak finding of its own.
            return None

        finding = score_order_finding(
            hypothesis,
            match,
            context=OrderScoringContext(
                effective_match_rate=effective_match_rate,
                focused_speed_band=focused_speed_band,
                per_location_dominant=per_location_dominant,
                min_match_rate=min_match_rate,
                constancy=self._prepared.speed_constancy,
                steadiness=self._prepared.speed_steadiness,
                connected_locations=self._connected_locations,
                wheel_shared_fraction=wheel_shared_fraction,
            ),
        )
        if hypothesis.suspected_source is VibrationSource.WHEEL_TIRE and only_while_braking(
            match, self._samples, self._per_sample_phases
        ):
            finding = as_brake_finding(finding, match.braking_sensor_levels)
        return finding
