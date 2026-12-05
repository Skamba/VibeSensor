"""Tests for FFT buffer flush on ESP32 sensor reset detection (issue #295)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from vibesensor.ingest.protocol_messages import DataMessage, HelloMessage
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.live.processor import SignalProcessor

# ---------------------------------------------------------------------------
# Unit: SignalProcessor.flush_sensor_buffer
# ---------------------------------------------------------------------------


def _make_processor(**kwargs) -> SignalProcessor:
    defaults = {
        "sample_rate_hz": 800,
        "waveform_seconds": 8,
        "waveform_display_hz": 100,
        "fft_n": 1024,
        "spectrum_max_hz": 200,
    }
    defaults.update(kwargs)
    return SignalProcessor(**defaults)


def test_flush_sensor_buffer_resets_count_and_write_idx() -> None:
    proc = _make_processor()
    rng = np.random.default_rng(42)
    samples = rng.standard_normal((500, 3)).astype(np.float32)
    proc.ingest("c1", samples, sample_rate_hz=800)

    proc.compute_metrics("c1", sample_rate_hz=800)
    assert proc.latest_metrics("c1")

    proc.flush_sensor_buffer("c1")

    assert proc.latest_sample_xyz("c1") is None
    assert proc.latest_metrics("c1") == {}
    assert proc.latest_analysis_time_range("c1") is None
    assert proc.compute_metrics("c1") == {}
    assert proc.multi_spectrum_payload(["c1"])["sensors"] == {}


def test_flush_unknown_sensor_is_safe() -> None:
    proc = _make_processor()
    # Should not raise
    proc.flush_sensor_buffer("nonexistent")
    assert proc.latest_sample_rate_hz("nonexistent") is None


def test_fft_waits_for_new_samples_after_flush() -> None:
    """After a flush the FFT should not be produced until fft_n new samples arrive."""
    fft_n = 1024
    proc = _make_processor(fft_n=fft_n)

    # Ingest enough for FFT
    rng = np.random.default_rng(42)
    samples = rng.standard_normal((fft_n, 3)).astype(np.float32)
    proc.ingest("c1", samples, sample_rate_hz=800)
    metrics = proc.compute_metrics("c1", sample_rate_hz=800)
    # A full window yields the spectrum and strength the flush must then withhold.
    assert "strength_metrics" in metrics["combined"]
    assert list(proc.multi_spectrum_payload(["c1"])["sensors"]) == ["c1"]

    # Flush
    proc.flush_sensor_buffer("c1")

    # Ingest fewer than fft_n samples
    partial = np.random.default_rng(43).standard_normal((fft_n // 2, 3)).astype(np.float32)
    proc.ingest("c1", partial, sample_rate_hz=800)
    metrics = proc.compute_metrics("c1", sample_rate_hz=800)
    # Should NOT have spectrum data because count < fft_n
    assert "strength_metrics" not in metrics["combined"]
    assert proc.multi_spectrum_payload(["c1"])["sensors"] == {}


def test_no_pre_reset_samples_contaminate_post_reset_fft() -> None:
    """Ensure pre-reset samples are gone and FFT is clean after flush + refill."""
    fft_n = 1024
    proc = _make_processor(fft_n=fft_n)

    # Ingest a strong 50 Hz signal (pre-reset)
    t = np.arange(fft_n, dtype=np.float64) / 800
    signal_50hz = (0.5 * np.sin(2 * np.pi * 50 * t)).astype(np.float32)
    zeros = np.zeros(fft_n, dtype=np.float32)
    pre_reset = np.stack([signal_50hz, zeros, zeros], axis=1)
    proc.ingest("c1", pre_reset, sample_rate_hz=800)

    pre_metrics = proc.compute_metrics("c1", sample_rate_hz=800)
    pre_peaks = pre_metrics.get("combined", {}).get("peaks", [])
    assert any(abs(p["hz"] - 50.0) < 2.0 for p in pre_peaks), "Pre-reset should detect 50 Hz"

    # --- Sensor reset ---
    proc.flush_sensor_buffer("c1")

    # Ingest a pure 120 Hz signal (post-reset) — completely different
    signal_120hz = (0.5 * np.sin(2 * np.pi * 120 * t)).astype(np.float32)
    zeros = np.zeros(fft_n, dtype=np.float32)
    post_reset = np.stack([signal_120hz, zeros, zeros], axis=1)
    proc.ingest("c1", post_reset, sample_rate_hz=800)

    post_metrics = proc.compute_metrics("c1", sample_rate_hz=800)
    post_peaks = post_metrics.get("combined", {}).get("peaks", [])
    # Should see 120 Hz, NOT 50 Hz residual
    assert any(abs(p["hz"] - 120.0) < 2.0 for p in post_peaks), "Post-reset should detect 120 Hz"
    # No residual 50 Hz peak
    assert not any(abs(p["hz"] - 50.0) < 2.0 for p in post_peaks), (
        "50 Hz should be gone after flush"
    )


# ---------------------------------------------------------------------------
# Shared constants / fixtures for registry reset tests
# ---------------------------------------------------------------------------

_SENSOR_ID = bytes.fromhex("aabbccddeeff")
_SAMPLES = np.zeros((200, 3), dtype=np.int16)
_ADDR = ("10.4.0.2", 50000)


def _data_msg(seq: int, t0_us: int) -> DataMessage:
    return DataMessage(
        sensor_id=_SENSOR_ID,
        seq=seq,
        t0_us=t0_us,
        sample_count=200,
        samples=_SAMPLES,
    )


@pytest.fixture
def registry_ctx(tmp_path: Path) -> SensorRegistry:
    """Registry pre-registered with a single sensor."""
    registry = SensorRegistry()
    registry.update_from_hello(
        HelloMessage(
            sensor_id=_SENSOR_ID,
            control_port=9010,
            sample_rate_hz=800,
            name="node",
            firmware_version="fw",
        ),
        ("10.4.0.2", 9010),
        now=1.0,
    )
    return registry


# ---------------------------------------------------------------------------
# Unit: registry.update_from_data returns reset flag
# ---------------------------------------------------------------------------


def test_registry_update_from_data_returns_false_on_normal_seq(registry_ctx) -> None:
    first_result = registry_ctx.update_from_data(_data_msg(100, 100_000), _ADDR, now=2.0)
    second_result = registry_ctx.update_from_data(_data_msg(101, 200_000), _ADDR, now=3.0)
    assert first_result.reset_detected is False
    assert second_result.reset_detected is False
