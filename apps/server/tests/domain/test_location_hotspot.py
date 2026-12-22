"""Hotspot confidence, and the lead a location needs to stand out."""

from __future__ import annotations

import pytest

from vibesensor.domain.location_hotspot import LocationHotspot


def _confidence(inputs: tuple[float, int, int]) -> float:
    dominance_ratio, location_count, total_samples = inputs
    return LocationHotspot.compute_confidence(
        dominance_ratio=dominance_ratio,
        location_count=location_count,
        total_samples=total_samples,
    )


class TestComputeConfidence:
    """LocationHotspot.compute_confidence staticmethod.

    confidence = dominance_component * location_component * (0.6 + 0.4 * sample_component),
    clamped to [0.05, 1.0]; dominance_component = (ratio - 1.0) / 0.5.
    """

    @pytest.mark.parametrize(
        ("dominance_ratio", "location_count", "total_samples", "expected"),
        [
            pytest.param(1.5, 1, 0, 0.6, id="zero-samples-keeps-sample-floor"),
            pytest.param(0.5, 1, 100, 0.05, id="minimum-floor"),
            pytest.param(1.0, 1, 50, 0.05, id="dominance-exactly-one"),
            pytest.param(10.0, 1, 1000, 1.0, id="maximum-cap"),
            pytest.param(1.25, 2, 10, 0.5 * (1.0 / 1.15), id="partial-dominance"),
            pytest.param(1.6, 1, 20, 1.0, id="clear-lead-at-one-location"),
            pytest.param(1.05, 6, 20, 0.1 / 1.75, id="faint-lead-over-six-locations"),
        ],
    )
    def test_exact_values(
        self, dominance_ratio: float, location_count: int, total_samples: int, expected: float
    ) -> None:
        result = _confidence((dominance_ratio, location_count, total_samples))
        assert result == pytest.approx(expected, abs=0.001)

    @pytest.mark.parametrize(
        ("stronger", "weaker"),
        [
            pytest.param((1.4, 1, 50), (1.4, 1, 3), id="fewer-samples-reduce-confidence"),
            pytest.param((1.4, 1, 20), (1.4, 5, 20), id="more-locations-reduce-confidence"),
        ],
    )
    def test_monotonic_in_samples_and_locations(
        self, stronger: tuple[float, int, int], weaker: tuple[float, int, int]
    ) -> None:
        assert _confidence(stronger) > _confidence(weaker)


class TestWeakSpatialThreshold:
    @pytest.mark.parametrize(
        ("location_count", "expected"),
        [
            pytest.param(None, LocationHotspot.WEAK_SPATIAL_BASELINE, id="none-count"),
            pytest.param(2, LocationHotspot.WEAK_SPATIAL_BASELINE, id="two-locations"),
            pytest.param(1, LocationHotspot.WEAK_SPATIAL_BASELINE, id="one-location-clamped"),
            pytest.param(0, LocationHotspot.WEAK_SPATIAL_BASELINE, id="zero-location-clamped"),
        ],
    )
    def test_weak_spatial_threshold_is_the_baseline_up_to_two_locations(
        self,
        location_count: int | None,
        expected: float,
    ) -> None:
        assert LocationHotspot.weak_spatial_threshold(location_count) == pytest.approx(
            expected,
            rel=1e-6,
        )

    def test_weak_spatial_threshold_monotonically_increasing(self) -> None:
        thresholds = [LocationHotspot.weak_spatial_threshold(n) for n in range(2, 8)]
        for low, high in zip(thresholds, thresholds[1:], strict=False):
            assert high > low
