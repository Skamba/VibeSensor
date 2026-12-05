from __future__ import annotations

import pytest
from test_support.synthetic_samples import axis_spectrum

from vibesensor.domain.strength_metrics import StrengthMetrics
from vibesensor.live.payload_types import SensorMetrics
from vibesensor.recording.sample_strength_metrics import (
    dominant_axis_from_metrics,
    dominant_hz_from_strength,
    extract_strength_data,
)
from vibesensor.recording.strength_metrics_codec import (
    strength_metrics_from_mapping,
    strength_peak_payloads,
)


class TestExtractStrengthData:
    def test_empty_metrics_returns_empty_strength_metrics(self) -> None:
        assert extract_strength_data(SensorMetrics()) == StrengthMetrics()

    def test_combined_strength_metrics_round_trip(self) -> None:
        metrics: SensorMetrics = {
            "combined": {
                "strength_metrics": {
                    "vibration_strength_db": 18.5,
                    "strength_bucket": "l3",
                    "peak_amp_g": 0.02,
                    "noise_floor_amp_g": 0.001,
                    "top_peaks": [
                        {
                            "hz": 45.0,
                            "amp": 0.015,
                            "vibration_strength_db": 18.5,
                            "strength_bucket": "l3",
                        }
                    ],
                },
            },
        }
        result = extract_strength_data(metrics)
        assert result.vibration_strength_db == pytest.approx(18.5)
        assert result.strength_bucket == "l3"
        assert strength_peak_payloads(result.top_peaks, max_items=8) == [
            {
                "hz": 45.0,
                "amp": 0.015,
                "vibration_strength_db": 18.5,
                "strength_bucket": "l3",
            }
        ]

    @pytest.mark.parametrize(
        ("top_peaks", "expected"),
        [
            pytest.param(
                [
                    {"hz": float("nan"), "amp": 0.01},
                    {"hz": 50.0, "amp": float("inf")},
                    {"hz": -1.0, "amp": 0.01},
                    {"hz": 50.0, "amp": 0.01},
                    "not_a_dict",
                ],
                [{"hz": 50.0, "amp": 0.01}],
                id="non-finite-negative-and-non-mapping",
            ),
            pytest.param(
                [
                    {"hz": 100.0, "amp": 0.0},
                    {"hz": 200.0, "amp": -1.0},
                    {"hz": 300.0, "amp": 0.5},
                ],
                [{"hz": 300.0, "amp": 0.5}],
                id="zero-and-negative-amp",
            ),
        ],
    )
    def test_invalid_peaks_are_filtered(
        self, top_peaks: list[object], expected: list[dict[str, float]]
    ) -> None:
        metrics: SensorMetrics = {"combined": {"strength_metrics": {"top_peaks": top_peaks}}}
        result = extract_strength_data(metrics)
        assert strength_peak_payloads(result.top_peaks, max_items=8) == expected

    def test_empty_bucket_treated_as_none(self) -> None:
        metrics: SensorMetrics = {
            "combined": {
                "strength_metrics": {
                    "vibration_strength_db": 5.0,
                    "strength_bucket": "",
                    "top_peaks": [],
                },
            },
        }
        result = extract_strength_data(metrics)
        assert result.strength_bucket is None
        assert result.vibration_strength_db == pytest.approx(5.0)

    def test_invalid_scalar_fields_degrade_to_none(self) -> None:
        result = extract_strength_data(
            {
                "combined": {
                    "strength_metrics": {
                        "vibration_strength_db": "bad",
                        "peak_amp_g": float("nan"),
                        "noise_floor_amp_g": "invalid",
                        "top_peaks": [{"hz": 50.0, "amp": 0.2}],
                    },
                },
            },
        )
        assert result.vibration_strength_db is None
        assert result.peak_amp_g is None
        assert result.noise_floor_amp_g is None
        assert result.dominant_hz == 50.0
        assert strength_peak_payloads(result.top_peaks, max_items=8) == [{"hz": 50.0, "amp": 0.2}]

    def test_to_peak_payloads_respects_max_items(self) -> None:
        metrics: SensorMetrics = {
            "combined": {
                "strength_metrics": {
                    "top_peaks": [{"hz": float(i), "amp": 0.01} for i in range(1, 12)],
                },
            },
        }
        result = extract_strength_data(metrics)
        assert len(result.top_peaks) == 11
        payloads = strength_peak_payloads(result.top_peaks, max_items=8)
        assert [payload["hz"] for payload in payloads] == [float(i) for i in range(1, 9)]


class TestDominantHzFromStrength:
    def test_returns_first_peak_hz(self) -> None:
        sm = strength_metrics_from_mapping({"top_peaks": [{"hz": 42.0, "amp": 0.5}]})
        assert dominant_hz_from_strength(sm) == 42.0

    def test_empty(self) -> None:
        assert dominant_hz_from_strength(StrengthMetrics()) is None

    def test_invalid_first_peak_does_not_scan_ahead(self) -> None:
        sm = strength_metrics_from_mapping(
            {
                "top_peaks": [
                    {"hz": "bad", "amp": 0.5},
                    {"hz": 99.0, "amp": 0.4},
                ],
            },
        )
        assert dominant_hz_from_strength(sm) is None


class TestDominantAxisFromMetrics:
    def test_returns_empty_when_no_dominant_frequency(self) -> None:
        assert dominant_axis_from_metrics(SensorMetrics(), dominant_hz=None) == ""

    def test_returns_axis_when_peak_match_is_clear(self) -> None:
        metrics: SensorMetrics = {
            "x": axis_spectrum((42.0, 0.3)),
            "y": axis_spectrum((42.0, 0.1)),
            "z": axis_spectrum(),
        }
        assert dominant_axis_from_metrics(metrics, dominant_hz=42.0) == "x"

    def test_returns_combined_when_multiple_axes_match_without_clear_winner(self) -> None:
        metrics: SensorMetrics = {
            "x": axis_spectrum((42.0, 0.2)),
            "y": axis_spectrum((42.0, 0.2)),
            "z": axis_spectrum(),
        }
        assert dominant_axis_from_metrics(metrics, dominant_hz=42.0) == "combined"

    def test_returns_empty_when_dominant_peak_has_no_axis_evidence(self) -> None:
        metrics: SensorMetrics = {
            "x": axis_spectrum((20.0, 0.1)),
            "y": axis_spectrum(),
            "z": axis_spectrum(),
        }
        assert dominant_axis_from_metrics(metrics, dominant_hz=42.0) == ""
