"""Guard extended processor edge cases for ingest, payload reuse, spectra, and eviction."""

from __future__ import annotations

import numpy as np
import pytest

from vibesensor.live.buffers import MAX_SENSOR_SAMPLE_RATE_HZ
from vibesensor.live.processor import SignalProcessor


def _make_processor(**kwargs) -> SignalProcessor:
    defaults = {
        "sample_rate_hz": 200,
        "waveform_seconds": 2,
        "fft_n": 256,
        "spectrum_max_hz": 100,
    }
    defaults.update(kwargs)
    return SignalProcessor(**defaults)


def _random_samples(n: int, *, seed: int = 42, scale: float = 0.01) -> np.ndarray:
    return (np.random.default_rng(seed).standard_normal((n, 3)) * scale).astype(np.float32)


def test_ingest_empty_samples() -> None:
    proc = _make_processor()
    proc.ingest("sensor1", np.empty((0, 3), dtype=np.float32))
    assert proc.latest_sample_xyz("sensor1") is None


def test_ingest_malformed_shape_dropped() -> None:
    proc = _make_processor()
    # Wrong shape: 1D array
    proc.ingest("sensor1", np.array([1.0, 2.0, 3.0], dtype=np.float32))
    assert proc.latest_sample_xyz("sensor1") is None


def test_ingest_with_sample_rate() -> None:
    proc = _make_processor()
    samples = np.array([[1.0, 2.0, 3.0]], dtype=np.float32)
    proc.ingest("sensor1", samples, sample_rate_hz=400)
    assert proc.latest_sample_rate_hz("sensor1") == 400


def test_ingest_clamps_excessive_sample_rate() -> None:
    proc = _make_processor(sample_rate_hz=200, waveform_seconds=2)
    samples = _random_samples(10)
    proc.ingest("sensor1", samples, sample_rate_hz=250_000)
    assert proc.latest_sample_rate_hz("sensor1") == MAX_SENSOR_SAMPLE_RATE_HZ


def test_latest_sample_rate_hz_default_zero() -> None:
    proc = _make_processor()
    samples = np.array([[1.0, 2.0, 3.0]], dtype=np.float32)
    proc.ingest("sensor1", samples)
    # No explicit sample rate set → returns None (0 is falsy)
    assert proc.latest_sample_rate_hz("sensor1") is None


def test_multi_spectrum_payload_omits_sensors_without_spectrum() -> None:
    proc = _make_processor()
    proc.ingest("sensor1", _random_samples(10))
    proc.compute_metrics("sensor1")
    assert proc.multi_spectrum_payload(["unknown", "sensor1"])["sensors"] == {}


@pytest.mark.parametrize(
    ("axes", "expected_mg"),
    [((1.0, 0.0, 0.0), 30.0), ((1.0, 1.0, 1.0), 30.0 * np.sqrt(3.0))],
    ids=["one-axis", "every-axis"],
)
def test_live_peak_mg_is_the_reports_mg_of_a_tone(
    axes: tuple[float, float, float], expected_mg: float
) -> None:
    # The live view and the report read one mg scale: a tone's peak, the axes as a vector.
    proc = _make_processor(sample_rate_hz=800, waveform_seconds=3, fft_n=2048, spectrum_max_hz=200)
    t = np.arange(2048) / 800.0
    tone = 0.03 * np.sin(2.0 * np.pi * 47.3 * t)
    samples = _random_samples(2048, scale=0.0005) + np.outer(tone, axes)
    proc.ingest("sensor1", samples.astype(np.float32), sample_rate_hz=800)
    proc.compute_metrics("sensor1")

    result = proc.multi_spectrum_payload(["sensor1"])["sensors"]["sensor1"]

    assert result["strength_metrics"]["top_peaks"][0]["hz"] == pytest.approx(47.3, abs=0.2)
    assert result["peak_mg"] == pytest.approx(expected_mg, rel=0.05)


def test_sensor_spectrum_payload_is_reused_until_next_compute() -> None:
    proc = _make_processor(sample_rate_hz=400, fft_n=128, spectrum_max_hz=150)
    proc.ingest("sensor1", _random_samples(300), sample_rate_hz=400)
    proc.compute_metrics("sensor1")

    first = proc.multi_spectrum_payload(["sensor1"])["sensors"]["sensor1"]
    assert proc.multi_spectrum_payload(["sensor1"])["sensors"]["sensor1"] is first

    proc.ingest("sensor1", _random_samples(10), sample_rate_hz=400)
    proc.compute_metrics("sensor1")
    assert proc.multi_spectrum_payload(["sensor1"])["sensors"]["sensor1"] is not first


def test_multi_spectrum_payload_empty() -> None:
    proc = _make_processor()
    result = proc.multi_spectrum_payload([])
    assert result["freq"] == []
    assert result["sensors"] == {}


def test_multi_spectrum_payload_fingerprint_is_order_stable_and_changes_with_new_compute() -> None:
    proc = _make_processor(sample_rate_hz=200, fft_n=128, spectrum_max_hz=100)
    samples = _random_samples(300)

    proc.ingest("c1", samples, sample_rate_hz=200)
    proc.ingest("c2", samples, sample_rate_hz=200)
    proc.compute_metrics("c1", sample_rate_hz=200)
    proc.compute_metrics("c2", sample_rate_hz=200)

    first = proc.multi_spectrum_payload(["c1", "c2"])
    reordered = proc.multi_spectrum_payload(["c2", "c1"])

    assert first["frame_fingerprint"] == reordered["frame_fingerprint"]

    proc.ingest("c1", samples, sample_rate_hz=200)
    proc.compute_metrics("c1", sample_rate_hz=200)

    updated = proc.multi_spectrum_payload(["c1", "c2"])

    assert updated["frame_fingerprint"] != first["frame_fingerprint"]


def test_sensors_with_other_bins_each_get_their_frequencies() -> None:
    proc = _make_processor(sample_rate_hz=200, fft_n=128, spectrum_max_hz=100)
    for sensor_id, rate_hz in (("c1", 200), ("c2", 200), ("c3", 320)):
        proc.ingest(sensor_id, _random_samples(300), sample_rate_hz=rate_hz)
        proc.compute_metrics(sensor_id, sample_rate_hz=rate_hz)

    mixed = proc.multi_spectrum_payload(["c1", "c2", "c3"])
    shared = proc.multi_spectrum_payload(["c1", "c2"])

    assert mixed["freq"] == []
    assert mixed["sensors"]["c1"]["freq"] == mixed["sensors"]["c2"]["freq"] == shared["freq"]
    assert mixed["sensors"]["c3"]["freq"][1] == pytest.approx(320 / 128)
    for sensor_id in ("c1", "c2"):
        assert "freq" not in shared["sensors"][sensor_id]


def test_evict_sensors() -> None:
    proc = _make_processor()
    samples = np.array([[1.0, 2.0, 3.0]], dtype=np.float32)
    proc.ingest("keep", samples)
    proc.ingest("evict", samples)
    proc.evict_sensors({"keep"})
    assert proc.latest_sample_xyz("keep") is not None
    assert proc.latest_sample_xyz("evict") is None


def test_an_unknown_sensor_has_no_data_and_can_be_flushed() -> None:
    proc = _make_processor()
    proc.flush_sensor_buffer("unknown")
    assert proc.latest_sample_xyz("unknown") is None
    assert proc.latest_sample_rate_hz("unknown") is None
    assert proc.compute_metrics("unknown") is None


def test_a_flushed_sensor_has_no_spectrum_until_a_full_block_of_new_samples() -> None:
    proc = _make_processor()  # fft_n=256
    proc.ingest("c1", _random_samples(256), sample_rate_hz=200)
    assert proc.compute_metrics("c1").spectrum is not None

    proc.flush_sensor_buffer("c1")

    assert proc.latest_sample_xyz("c1") is None
    assert proc.latest_metrics("c1") is None
    assert proc.compute_metrics("c1") is None
    assert proc.multi_spectrum_payload(["c1"])["sensors"] == {}

    proc.ingest("c1", _random_samples(128), sample_rate_hz=200)
    assert proc.compute_metrics("c1").spectrum is None
    assert proc.multi_spectrum_payload(["c1"])["sensors"] == {}
    proc.ingest("c1", _random_samples(128), sample_rate_hz=200)
    assert proc.compute_metrics("c1").spectrum is not None
