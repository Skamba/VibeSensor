"""Boundary tests for compute_vibration_strength_db.

Covers edge cases: all-zero input, flat spectrum, NaN and negative values,
single-bin, very large spectrum, and no-peak-above-threshold scenarios.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from vibesensor.dsp.strength_bands import bucket_for_strength
from vibesensor.dsp.vibration_strength import (
    compute_vibration_strength_db,
    vibration_strength_db_scalar,
)

_NAN = float("nan")


class TestComputeVibrationStrengthBoundaries:
    def test_empty_input(self) -> None:
        result = compute_vibration_strength_db(
            freq_hz=[],
            combined_spectrum_amp_g_values=[],
        )
        assert result["vibration_strength_db"] == 0.0
        assert result["top_peaks"] == []

    def test_all_zero_amplitude(self) -> None:
        result = compute_vibration_strength_db(
            freq_hz=[1.0, 2.0, 3.0, 4.0, 5.0],
            combined_spectrum_amp_g_values=[0.0, 0.0, 0.0, 0.0, 0.0],
        )
        assert result == {
            "vibration_strength_db": 0.0,
            "peak_amp_g": 0.0,
            "noise_floor_amp_g": 0.0,
            "strength_bucket": "l0",
            "top_peaks": [],
        }
        assert isinstance(result["peak_amp_g"], float)
        assert isinstance(result["noise_floor_amp_g"], float)

    @pytest.mark.parametrize(
        ("freq_hz", "amp", "floor_amp_g"),
        [
            pytest.param([float(i) for i in range(100)], [0.01] * 100, 0.01, id="flat_spectrum"),
            pytest.param([10.0], [0.05], 0.05, id="single_bin"),
        ],
    )
    def test_a_spectrum_without_a_peak_has_no_strength(
        self, freq_hz: list[float], amp: list[float], floor_amp_g: float
    ) -> None:
        result = compute_vibration_strength_db(freq_hz=freq_hz, combined_spectrum_amp_g_values=amp)
        assert result == {
            "vibration_strength_db": 0.0,
            "peak_amp_g": 0.0,
            "noise_floor_amp_g": pytest.approx(floor_amp_g),
            "strength_bucket": "l0",
            "top_peaks": [],
        }

    def test_two_bins_rate_the_louder_one_over_their_p20_floor(self) -> None:
        result = compute_vibration_strength_db(
            freq_hz=[1.0, 2.0], combined_spectrum_amp_g_values=[0.01, 0.05]
        )
        # Both bins sit inside the peak's exclusion zone: the floor is their P20.
        floor = float(np.quantile([0.01, 0.05], 0.20))
        peak = math.sqrt((0.01**2 + 0.05**2) / 2)
        assert [p["hz"] for p in result["top_peaks"]] == [2.0]
        assert result["peak_amp_g"] == pytest.approx(peak)
        assert result["noise_floor_amp_g"] == pytest.approx(floor)
        assert result["vibration_strength_db"] == pytest.approx(
            vibration_strength_db_scalar(peak_band_rms_amp_g=peak, floor_amp_g=floor)
        )

    def test_mismatched_lengths_use_the_bins_both_have(self) -> None:
        result = compute_vibration_strength_db(
            freq_hz=[1.0, 2.0, 3.0], combined_spectrum_amp_g_values=[0.01, 0.05]
        )
        assert result == compute_vibration_strength_db(
            freq_hz=[1.0, 2.0], combined_spectrum_amp_g_values=[0.01, 0.05]
        )

    def test_negative_amplitudes_count_as_zero(self) -> None:
        # An amplitude spectrum is never negative (FFT magnitudes, then an RMS
        # over the axes); a negative value is read as no amplitude at all.
        freq = [1.0, 2.0, 3.0, 4.0, 5.0]
        result = compute_vibration_strength_db(
            freq_hz=freq, combined_spectrum_amp_g_values=[-0.01, -0.05, 0.01, -0.02, 0.0]
        )
        assert result == compute_vibration_strength_db(
            freq_hz=freq, combined_spectrum_amp_g_values=[0.0, 0.0, 0.01, 0.0, 0.0]
        )

    @pytest.mark.parametrize(
        ("bins", "peak_idx", "peak_amp"),
        [
            pytest.param(20, 10, 0.10, id="clear_peak"),
            pytest.param(1000, 500, 0.20, id="large_spectrum"),
        ],
    )
    def test_one_clear_peak_reads_its_band_rms_over_the_floor(
        self, bins: int, peak_idx: int, peak_amp: float
    ) -> None:
        amp = [0.001] * bins
        amp[peak_idx] = peak_amp
        result = compute_vibration_strength_db(
            freq_hz=[float(i) for i in range(bins)],
            combined_spectrum_amp_g_values=amp,
        )
        # The peak band spans the peak bin and one floor bin either side.
        band_rms = math.sqrt((peak_amp**2 + 2 * 0.001**2) / 3)
        expected_db = vibration_strength_db_scalar(peak_band_rms_amp_g=band_rms, floor_amp_g=0.001)
        assert result["top_peaks"][0]["hz"] == float(peak_idx)
        assert result["peak_amp_g"] == pytest.approx(band_rms)
        assert result["noise_floor_amp_g"] == pytest.approx(0.001)
        assert result["vibration_strength_db"] == pytest.approx(expected_db)
        assert result["strength_bucket"] == bucket_for_strength(expected_db)

    def test_first_interior_candidate_with_stronger_left_neighbor_is_not_reported(self) -> None:
        result = compute_vibration_strength_db(
            freq_hz=[0.0, 1.0, 2.0],
            combined_spectrum_amp_g_values=[10.0, 6.0, 1.0],
        )
        assert result["top_peaks"] == []
        assert result["vibration_strength_db"] == 0.0
        assert result["peak_amp_g"] == 0.0

    def test_equal_peaks_rank_the_higher_bin_first(self) -> None:
        # The same on every platform, as a sort's order of equal values is not:
        # the post-stop replay's strengths must be the live tick's.
        freq = [float(i) for i in range(100)]
        amp = [0.001] * 100
        for i in range(5, 95, 4):  # more equal peaks than a spectrum's candidates
            amp[i] = 0.05
        result = compute_vibration_strength_db(
            freq_hz=freq, combined_spectrum_amp_g_values=amp, top_n=3
        )
        assert [peak["hz"] for peak in result["top_peaks"]] == [93.0, 89.0, 85.0]

    def test_last_bin_peak_is_still_reported(self) -> None:
        result = compute_vibration_strength_db(
            freq_hz=[0.0, 1.0, 2.0, 3.0, 4.0],
            combined_spectrum_amp_g_values=[0.001, 0.001, 0.001, 0.004, 0.08],
        )
        # The band holds the bins within 1.2 Hz the spectrum has: 3 and 4 Hz.
        band_rms = math.sqrt((0.004**2 + 0.08**2) / 2.0)
        assert [peak["hz"] for peak in result["top_peaks"]] == [pytest.approx(4.0)]
        assert result["peak_amp_g"] == pytest.approx(band_rms)
        assert result["vibration_strength_db"] == pytest.approx(
            20.0 * math.log10((band_rms + 0.05 * 0.001) / (0.001 + 0.05 * 0.001))
        )


# -- vibration_strength_db_scalar direct tests --------------------------------


class TestVibrationStrengthDbScalar:
    """Direct unit tests for the dB scalar computation."""

    def test_large_peak_gives_its_ratio_over_the_floor_in_db(self) -> None:
        db = vibration_strength_db_scalar(peak_band_rms_amp_g=1.0, floor_amp_g=0.001)
        # The default epsilon is 5 % of the floor.
        eps = 0.05 * 0.001
        assert db == pytest.approx(20.0 * math.log10((1.0 + eps) / (0.001 + eps)))

    @pytest.mark.parametrize(
        ("peak", "floor", "expected_db"),
        [
            # A NaN peak reads as 0 g: under a 0.01 g floor (epsilon 5 % of it).
            pytest.param(_NAN, 0.01, 20.0 * math.log10(5e-4 / (0.01 + 5e-4)), id="nan_peak"),
            # A NaN floor reads as 0 g: the epsilon drops to its 1e-9 g minimum.
            pytest.param(0.01, _NAN, 20.0 * math.log10((0.01 + 1e-9) / 1e-9), id="nan_floor"),
            pytest.param(-0.5, -0.3, 0.0, id="negative_inputs"),
        ],
    )
    def test_invalid_inputs_read_as_zero_g(
        self, peak: float, floor: float, expected_db: float
    ) -> None:
        """NaN or negative inputs are clamped to 0 g before the ratio is taken."""
        db = vibration_strength_db_scalar(peak_band_rms_amp_g=peak, floor_amp_g=floor)
        assert db == pytest.approx(expected_db)
