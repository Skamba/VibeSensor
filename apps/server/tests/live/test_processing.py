"""Exercise end-to-end processor behavior around ingest, locking, and spectra."""

from __future__ import annotations

import time
from math import pi
from threading import Event, Thread
from unittest.mock import patch

import numpy as np
import pytest

from vibesensor.dsp.fft_analysis import axis_peaks_from_spectrum
from vibesensor.live.processor import SignalProcessor


def _make_3axis(x: np.ndarray) -> np.ndarray:
    """Stack *x* into an (N, 3) array with y/z zeroed — common test helper."""
    return np.stack([x, np.zeros_like(x), np.zeros_like(x)], axis=1)


def test_processing_scales_to_g_detrends_dc_and_tracks_peak() -> None:
    sample_rate_hz = 800
    fft_n = 2048

    def _processor(accel_scale_g_per_lsb: float | None) -> SignalProcessor:
        return SignalProcessor(
            sample_rate_hz=sample_rate_hz,
            waveform_seconds=8,
            waveform_display_hz=100,
            fft_n=fft_n,
            spectrum_max_hz=200,
            accel_scale_g_per_lsb=accel_scale_g_per_lsb,
        )

    t = np.arange(fft_n, dtype=np.float64) / sample_rate_hz
    sine_g = 0.05 * np.sin(2.0 * pi * 20.0 * t)
    # Raw LSB input riding on a 1 g offset, against the same sine already in g.
    raw_lsb = _make_3axis((1.0 + sine_g) * 256.0).astype(np.int16)
    scaled = _processor(1.0 / 256.0)
    scaled.ingest("c1", raw_lsb, sample_rate_hz=sample_rate_hz)
    reference = _processor(None)
    reference.ingest("c1", _make_3axis(sine_g).astype(np.float32), sample_rate_hz=sample_rate_hz)

    metrics = scaled.compute_metrics("c1", sample_rate_hz=sample_rate_hz)
    reference_metrics = reference.compute_metrics("c1", sample_rate_hz=sample_rate_hz)
    x_peak = max(
        axis_peaks_from_spectrum(freq_slice=metrics["x"]["freq"], amp_slice=metrics["x"]["amp"]),
        key=lambda peak: peak["amp"],
    )
    reference_peak = max(
        axis_peaks_from_spectrum(
            freq_slice=reference_metrics["x"]["freq"], amp_slice=reference_metrics["x"]["amp"]
        ),
        key=lambda peak: peak["amp"],
    )
    assert abs(x_peak["hz"] - 20.0) < 1.0
    # Scaled to g and with the offset removed, the LSB input matches the g input
    # (up to int16 quantization).
    assert x_peak["amp"] == pytest.approx(reference_peak["amp"], rel=0.05)
    combined = metrics["combined"]
    peaks = combined["peaks"]
    assert peaks
    assert any(abs(float(peak["hz"]) - 20.0) < 1.0 for peak in peaks)


def test_processing_combined_strength_top_peaks_includes_eight_candidates() -> None:
    sample_rate_hz = 800
    fft_n = 4096
    processor = SignalProcessor(
        sample_rate_hz=sample_rate_hz,
        waveform_seconds=8,
        waveform_display_hz=100,
        fft_n=fft_n,
        spectrum_max_hz=200,
    )

    t = np.arange(fft_n, dtype=np.float64) / sample_rate_hz
    freqs = [12.0, 20.0, 28.0, 36.0, 44.0, 52.0, 60.0, 68.0]
    x = sum(0.02 * np.sin(2.0 * pi * freq * t) for freq in freqs).astype(np.float32)
    samples = _make_3axis(x)
    processor.ingest("c1", samples, sample_rate_hz=sample_rate_hz)

    metrics = processor.compute_metrics("c1", sample_rate_hz=sample_rate_hz)
    top_peaks = metrics["combined"]["strength_metrics"]["top_peaks"]
    assert sorted(float(peak["hz"]) for peak in top_peaks) == pytest.approx(freqs, abs=0.3)


def test_latest_spectra_hand_the_live_order_reads_each_computed_sensors_spectrum() -> None:
    """What ``OrderHearing`` places the fixed tones and order bands from, every tick."""
    sample_rate_hz = 800
    fft_n = 4096
    processor = SignalProcessor(
        sample_rate_hz=sample_rate_hz,
        waveform_seconds=8,
        waveform_display_hz=100,
        fft_n=fft_n,
        spectrum_max_hz=200,
    )
    t = np.arange(fft_n, dtype=np.float64) / sample_rate_hz
    freqs = [12.0, 20.0, 28.0, 36.0, 44.0, 52.0, 60.0, 68.0, 76.0]
    x = sum(0.02 * np.sin(2.0 * pi * freq * t) for freq in freqs).astype(np.float32)
    processor.ingest("c1", _make_3axis(x), sample_rate_hz=sample_rate_hz)
    processor.ingest("c2", _make_3axis(x), sample_rate_hz=sample_rate_hz)  # never computed
    metrics = processor.compute_metrics("c1", sample_rate_hz=sample_rate_hz)

    spectra = processor.latest_spectra(["c1", "c2", "unknown"])

    assert list(spectra) == ["c1"]
    live = spectra["c1"]
    strength = metrics["combined"]["strength_metrics"]
    # The same combined spectrum the live ``spectra`` payload shows.
    shown = processor.multi_spectrum_payload(["c1"])
    assert np.allclose(live.spectrum.freq_hz, shown["freq"])
    assert np.allclose(live.spectrum.amp_g, shown["sensors"]["c1"]["combined_spectrum_amp_g"])
    assert live.window_s == pytest.approx(fft_n / sample_rate_hz)
    assert live.floor_amp_g == strength["noise_floor_amp_g"]
    # The eight ranked peaks a recorded sample keeps, as (hz, amp) pairs.
    assert live.peaks == tuple((peak["hz"], peak["amp"]) for peak in strength["top_peaks"][:8])
    assert len(live.peaks) == 8
    assert all(hz > 0 and amp > 0 for hz, amp in live.peaks)
    assert {round(hz) for hz, _amp in live.peaks} <= {round(freq) for freq in freqs}

    # New samples, a new spectrum: the order reads tell it from the one they used.
    processor.ingest("c1", _make_3axis(x[:400]), sample_rate_hz=sample_rate_hz)
    processor.compute_metrics("c1", sample_rate_hz=sample_rate_hz)
    assert processor.latest_spectra(["c1"])["c1"].generation == live.generation + 1


def test_sensors_with_recent_data_filters_stale() -> None:
    processor = SignalProcessor(
        sample_rate_hz=800,
        waveform_seconds=8,
        waveform_display_hz=100,
        fft_n=1024,
        spectrum_max_hz=200,
    )

    samples = np.zeros((10, 3), dtype=np.float32)
    with patch("vibesensor.live.processor.time") as mock_time:
        mock_time.monotonic.return_value = time.monotonic() - 10.0
        processor.ingest("c2", samples, sample_rate_hz=800)
    processor.ingest("c1", samples, sample_rate_hz=800)

    result = processor.sensors_with_recent_data(["c1", "c2", "c3"], max_age_s=3.0)
    assert result == ["c1"]


def test_ingest_not_blocked_during_compute() -> None:
    """Regression: ingest must stay responsive while compute_metrics runs in a thread.

    Before the snapshot-based refactor, compute_metrics held the processor
    lock for the entire FFT computation, blocking ingest on the event loop.
    The FFT is parked mid-compute here, so an ingest that waits on it never
    returns while it is parked, however fast the host.
    """
    sample_rate_hz = 800
    fft_n = 2048
    processor = SignalProcessor(
        sample_rate_hz=sample_rate_hz,
        waveform_seconds=8,
        waveform_display_hz=100,
        fft_n=fft_n,
        spectrum_max_hz=200,
    )
    seed = np.random.default_rng(42).standard_normal((fft_n * 2, 3)).astype(np.float32)
    processor.ingest("c1", seed, sample_rate_hz=sample_rate_hz)

    computing = Event()
    release_compute = Event()
    compute_fft = processor._metrics.compute

    def _parked_compute(snapshot):
        computing.set()
        release_compute.wait(2.0)
        return compute_fft(snapshot)

    with patch.object(processor._metrics, "compute", _parked_compute):
        worker = Thread(
            target=processor.compute_metrics, args=("c1",), kwargs={"sample_rate_hz": 800}
        )
        worker.start()
        try:
            assert computing.wait(2.0)
            ingest = Thread(
                target=processor.ingest,
                args=("c2", np.zeros((50, 3), dtype=np.float32)),
                kwargs={"sample_rate_hz": sample_rate_hz},
            )
            ingest.start()
            ingest.join(timeout=0.5)
            ingested_during_compute = not ingest.is_alive()
        finally:
            release_compute.set()
            worker.join(timeout=2.0)
            ingest.join(timeout=2.0)

    assert ingested_during_compute, "ingest waited for the FFT computation"
    assert processor.latest_metrics("c1"), "the parked compute still completed"


def test_intake_stats_tracks_samples_and_compute() -> None:
    processor = SignalProcessor(
        sample_rate_hz=800,
        waveform_seconds=8,
        waveform_display_hz=100,
        fft_n=1024,
        spectrum_max_hz=200,
    )
    stats_before = processor.intake_stats()
    assert stats_before["total_ingested_samples"] == 0
    assert stats_before["total_compute_calls"] == 0

    samples = np.zeros((100, 3), dtype=np.float32)
    processor.ingest("c1", samples, sample_rate_hz=800)

    stats_after_ingest = processor.intake_stats()
    assert stats_after_ingest["total_ingested_samples"] == 100

    # Seed enough data for FFT
    big_chunk = np.zeros((1024, 3), dtype=np.float32)
    processor.ingest("c1", big_chunk, sample_rate_hz=800)
    processor.compute_metrics("c1", sample_rate_hz=800)

    stats_after_compute = processor.intake_stats()
    assert stats_after_compute["total_compute_calls"] == 1
    assert stats_after_compute["last_compute_duration_s"] > 0


def test_spectrum_min_hz_excludes_low_frequency_bins() -> None:
    """spectrum_min_hz should prevent sub-cutoff bins from appearing in peaks."""
    sample_rate_hz = 800
    fft_n = 2048
    min_hz = 5.0
    processor = SignalProcessor(
        sample_rate_hz=sample_rate_hz,
        waveform_seconds=8,
        waveform_display_hz=100,
        fft_n=fft_n,
        spectrum_min_hz=min_hz,
        spectrum_max_hz=200,
    )

    # Inject a strong 2 Hz signal (below spectrum_min_hz) + a 20 Hz signal.
    t = np.arange(fft_n, dtype=np.float64) / sample_rate_hz
    x = (0.1 * np.sin(2.0 * pi * 2.0 * t) + 0.05 * np.sin(2.0 * pi * 20.0 * t)).astype(np.float32)
    samples = _make_3axis(x)
    processor.ingest("c1", samples, sample_rate_hz=sample_rate_hz)

    metrics = processor.compute_metrics("c1", sample_rate_hz=sample_rate_hz)
    combined_peaks = metrics.get("combined", {}).get("peaks", [])
    # No peak should be below spectrum_min_hz.
    for peak in combined_peaks:
        assert float(peak["hz"]) >= min_hz, f"Peak at {peak['hz']} Hz is below {min_hz} Hz cutoff"
    # The 20 Hz peak should still be present.
    assert any(abs(float(p["hz"]) - 20.0) < 1.0 for p in combined_peaks)


def test_spectrum_min_hz_zero_allows_all_frequencies() -> None:
    """spectrum_min_hz=0 should behave like no cutoff (existing default)."""
    sample_rate_hz = 400
    fft_n = 1024
    processor = SignalProcessor(
        sample_rate_hz=sample_rate_hz,
        waveform_seconds=8,
        waveform_display_hz=100,
        fft_n=fft_n,
        spectrum_min_hz=0.0,
        spectrum_max_hz=200,
    )

    t = np.arange(fft_n, dtype=np.float64) / sample_rate_hz
    x = (0.1 * np.sin(2.0 * pi * 2.0 * t)).astype(np.float32)
    samples = _make_3axis(x)
    processor.ingest("c1", samples, sample_rate_hz=sample_rate_hz)

    metrics = processor.compute_metrics("c1", sample_rate_hz=sample_rate_hz)
    combined_peaks = metrics.get("combined", {}).get("peaks", [])
    # With min_hz=0, the 2 Hz peak should appear.
    assert any(abs(float(p["hz"]) - 2.0) < 1.0 for p in combined_peaks)
