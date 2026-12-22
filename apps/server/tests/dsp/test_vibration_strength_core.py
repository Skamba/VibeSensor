"""The order statistics, floors and bands behind a spectrum's strength."""

from __future__ import annotations

import math

import numpy as np
import pytest

from vibesensor.dsp.vibration_strength import (
    combined_spectrum_amp_g,
    compute_vibration_strength_db,
    compute_vibration_strength_rows,
    percentile,
)


@pytest.mark.parametrize(
    ("values", "q", "expected"),
    [
        pytest.param([], 0.5, 0.0, id="empty"),
        pytest.param([5.0], 0.5, 5.0, id="single"),
        pytest.param([1.0, 2.0, 3.0], 0.0, 1.0, id="p0_first"),
        pytest.param([1.0, 2.0, 3.0], 1.0, 3.0, id="p100_last"),
        pytest.param([1.0, 2.0, 3.0], 0.5, 2.0, id="p50_middle"),
        pytest.param([1.0, 2.0, 3.0], 1.5, 3.0, id="q_clamped_above_1"),
        pytest.param([1.0, 2.0, 3.0], -0.5, 1.0, id="q_clamped_below_0"),
    ],
)
def test_percentile(values: list[float], q: float, expected: float) -> None:
    assert percentile(values, q) == expected


@pytest.mark.parametrize(
    ("axes", "expected"),
    [
        pytest.param([[1.0, 2.0, 3.0]], [1.0, 2.0, 3.0], id="one-axis"),
        pytest.param([[3.0], [4.0], [0.0]], [math.sqrt(25.0 / 3.0)], id="three-axes"),
        pytest.param([[3.0], [math.nan], [math.inf]], [math.sqrt(3.0)], id="not-finite-is-zero"),
    ],
)
def test_the_combined_spectrum_is_the_axes_rms(
    axes: list[list[float]], expected: list[float]
) -> None:
    assert combined_spectrum_amp_g(np.array(axes)).tolist() == pytest.approx(expected)


def test_only_a_dc_bin_is_kept_out_of_the_noise() -> None:
    noise = [0.001, 0.05, 0.02, 0.02, 0.02, 0.30]
    band_hz = [5.0, 10.0, 15.0, 20.0, 25.0, 30.0]

    without_dc = compute_vibration_strength_db(
        freq_hz=band_hz, combined_spectrum_amp_g_values=noise
    )
    # Gravity's 1 g at 0 Hz would raise the threshold over every peak.
    with_dc = compute_vibration_strength_db(
        freq_hz=[0.0, *band_hz], combined_spectrum_amp_g_values=[1.0, *noise]
    )

    assert [peak["hz"] for peak in without_dc["top_peaks"]] == [30.0]
    # The median of the bins that are no peak.
    assert without_dc["noise_floor_amp_g"] == pytest.approx(0.02)
    assert [peak["hz"] for peak in with_dc["top_peaks"]] == [30.0]


def test_the_floor_leaves_out_the_peaks_neighbourhood_and_the_band_takes_it_in() -> None:
    # Bins of 1 Hz: a peak's band and its exclusion from the floor (1.2 Hz) are
    # the peak bin and one either side.
    amp = np.full(21, 0.01)
    amp[9:12] = [0.05, 0.10, 0.05]

    metrics = compute_vibration_strength_db(
        freq_hz=np.arange(20.0, 41.0), combined_spectrum_amp_g_values=amp
    )

    assert metrics["noise_floor_amp_g"] == pytest.approx(0.01)
    assert metrics["peak_amp_g"] == pytest.approx(math.sqrt((0.05**2 + 0.10**2 + 0.05**2) / 3))


def test_spectra_taken_together_are_each_taken_as_alone() -> None:
    # The post-stop replay takes many windows' strengths at once; each must be
    # what its window has on its own, peaks, floors and local floors alike.
    rng = np.random.default_rng(5)
    freq_hz = np.arange(25, 1001) * 0.390625
    spectra = np.abs(rng.normal(0.0, 0.002, size=(40, freq_hz.size)))
    for row in spectra[::2]:
        for centre in rng.uniform(5.0, 380.0, size=int(rng.integers(1, 10))):
            row += rng.uniform(0.005, 0.2) * np.exp(-0.5 * ((freq_hz - centre) / 0.6) ** 2)
    spectra[3] = 0.001  # flat: no peaks
    spectra[7] = np.round(spectra[7], 3)  # flat tops
    spectra[11, :50] = 0.0
    spectra = spectra.astype(np.float32)

    together = compute_vibration_strength_rows(freq_hz=freq_hz, spectra=spectra)
    alone = [
        compute_vibration_strength_db(
            freq_hz=freq_hz,
            combined_spectrum_amp_g_values=row,
        )
        for row in spectra
    ]

    assert [together.metrics(row) for row in range(len(spectra))] == alone
    assert not alone[3]["top_peaks"]
    assert together.peak_row.size > 100
