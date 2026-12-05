"""Behavior of sensor ring buffers and the processor's snapshot → compute → commit cycle."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pytest

from vibesensor.dsp.fft_analysis import axis_peaks_from_spectrum
from vibesensor.live.buffers import MAX_SENSOR_SAMPLE_RATE_HZ, SensorBuffer
from vibesensor.live.models import MetricsComputationResult, MetricsSnapshot
from vibesensor.live.processor import SignalProcessor


def _processor(**overrides: object) -> SignalProcessor:
    kwargs: dict[str, object] = {
        "sample_rate_hz": 200,
        "waveform_seconds": 2,
        "waveform_display_hz": 50,
        "fft_n": 128,
        "spectrum_max_hz": 100.0,
    }
    kwargs.update(overrides)
    return SignalProcessor(**kwargs)  # type: ignore[arg-type]


def _noise(n: int, *, seed: int = 0, scale: float = 1.0) -> np.ndarray:
    return (np.random.default_rng(seed).standard_normal((n, 3)) * scale).astype(np.float32)


def _buffer(capacity: int = 4) -> SensorBuffer:
    return SensorBuffer(data=np.zeros((3, capacity), dtype=np.float32), capacity=capacity)


def _result(buf: SensorBuffer, **overrides: object) -> MetricsComputationResult:
    fields: dict[str, object] = {
        "sensor_id": "c",
        "sample_rate_hz": 200,
        "ingest_generation": buf.ingest_generation,
        "metrics": {"combined": {"peaks": [{"hz": 12.0, "amp": 1.0}]}},
        "spectrum_by_axis": {},
        "strength_metrics": {},
        "has_fft_data": False,
        "duration_s": 0.01,
        "buffer_epoch": buf.buffer_epoch,
        "reset_generation": buf.reset_generation,
    }
    fields.update(overrides)
    return MetricsComputationResult(**fields)  # type: ignore[arg-type]


def _intercept_compute(
    proc: SignalProcessor,
    monkeypatch: pytest.MonkeyPatch,
    during_compute: Callable[[], None] | None = None,
) -> list[MetricsSnapshot]:
    """Record compute snapshots and optionally mutate the processor mid-compute."""
    snapshots: list[MetricsSnapshot] = []
    real_compute = proc._metrics.compute

    def _compute(snapshot: MetricsSnapshot) -> MetricsComputationResult:
        snapshots.append(snapshot)
        result = real_compute(snapshot)
        if during_compute is not None:
            during_compute()
        return result

    monkeypatch.setattr(proc._metrics, "compute", _compute)
    return snapshots


# -- SensorBuffer ------------------------------------------------------------


def test_append_writes_in_order_and_wraps_with_saturating_count() -> None:
    buf = _buffer(capacity=4)
    first = np.arange(9, dtype=np.float32).reshape(3, 3)
    buf.append(first, t0_us=1_000_000)
    assert (buf.write_idx, buf.count, buf.ingest_generation) == (3, 3, 1)
    np.testing.assert_array_equal(buf.copy_latest(3), first.T)

    second = np.arange(100, 109, dtype=np.float32).reshape(3, 3)
    buf.append(second, t0_us=None)
    assert (buf.write_idx, buf.count) == (2, 4)
    np.testing.assert_array_equal(buf.copy_latest(4), np.vstack([first[-1:], second]).T)
    assert buf.last_t0_us == 1_000_000
    assert buf.samples_since_t0 == 6


def test_append_keeps_newest_t0_anchor_and_clamps_sample_counter() -> None:
    buf = _buffer(capacity=8)
    buf.append(np.ones((4, 3), dtype=np.float32), t0_us=1_000_000)
    buf.append(np.ones((2, 3), dtype=np.float32), t0_us=900_000)
    assert buf.last_t0_us == 1_000_000
    assert buf.samples_since_t0 == 6

    buf.samples_since_t0 = (2**28) - 1
    buf.append(np.ones((2, 3), dtype=np.float32), t0_us=None)
    assert buf.samples_since_t0 == 2**28


@pytest.mark.parametrize(
    ("new_capacity", "expected_capacity", "expected_count"),
    [(10, 10, 10), (20, 20, 10), (5, 5, 5), (0, 1, 1), (-10, 1, 1)],
    ids=["same", "grow", "shrink", "zero", "negative"],
)
def test_resize_keeps_newest_samples(
    new_capacity: int,
    expected_capacity: int,
    expected_count: int,
) -> None:
    buf = _buffer(capacity=10)
    samples = np.arange(30, dtype=np.float32).reshape(10, 3)
    buf.append(samples, t0_us=None)

    buf.resize(new_capacity)

    assert buf.capacity == expected_capacity
    assert buf.count == expected_count
    np.testing.assert_array_equal(buf.copy_latest(expected_count), samples[-expected_count:].T)


def test_reset_clears_samples_and_bumps_generations() -> None:
    buf = _buffer(capacity=8)
    buf.append(np.ones((8, 3), dtype=np.float32), t0_us=5_000_000)
    buf.commit_metrics(_result(buf))
    buf.cached_spectrum_payload = {"combined_spectrum_amp_g": [], "strength_metrics": {}}  # type: ignore[typeddict-item]
    reset_generation = buf.reset_generation
    ingest_generation = buf.ingest_generation

    buf.reset()

    assert (buf.count, buf.write_idx, buf.last_t0_us, buf.samples_since_t0) == (0, 0, 0, 0)
    assert buf.reset_generation == reset_generation + 1
    assert buf.ingest_generation == ingest_generation + 1
    assert (buf.compute_generation, buf.compute_sample_rate_hz) == (-1, 0)
    assert buf.latest_metrics == {}
    assert buf.cached_spectrum_payload is None
    np.testing.assert_array_equal(buf.data, np.zeros_like(buf.data))


@pytest.mark.parametrize(
    "stale_field",
    ["buffer_epoch", "reset_generation", "ingest_generation"],
)
def test_commit_rejects_results_from_replaced_reset_or_older_buffer_state(
    stale_field: str,
) -> None:
    buf = _buffer()
    buf.append(np.ones((4, 3), dtype=np.float32), t0_us=None)
    buf.buffer_epoch = 3
    buf.reset_generation = 2
    buf.compute_generation = buf.ingest_generation
    stale_value = getattr(buf, stale_field) - 1

    assert buf.commit_metrics(_result(buf, **{stale_field: stale_value})) is False
    assert buf.latest_metrics == {}
    assert buf.commit_metrics(_result(buf)) is True
    assert buf.latest_metrics["combined"]["peaks"] == [{"hz": 12.0, "amp": 1.0}]


def test_a_sensor_rate_resizes_its_buffer_and_is_clamped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    proc = _processor()  # waveform_seconds=2
    proc.ingest("c", _noise(4), sample_rate_hz=100)
    proc.ingest("c", _noise(300, seed=1), sample_rate_hz=100)
    assert proc.buffer_overflow_drops() == 100  # holds 2 s at 100 Hz

    with caplog.at_level("WARNING"):
        proc.compute_metrics("c", sample_rate_hz=250_000)
    assert proc.latest_sample_rate_hz("c") == MAX_SENSOR_SAMPLE_RATE_HZ
    proc.ingest("c", _noise(MAX_SENSOR_SAMPLE_RATE_HZ * 2, seed=2), sample_rate_hz=250_000)
    assert proc.buffer_overflow_drops() == 100  # a rate learned by compute resized too
    assert "Clamped sensor sample_rate_hz from 250000" in caplog.text


def test_repr_is_compact() -> None:
    buf = _buffer(capacity=1024)
    assert repr(buf) == (
        "SensorBuffer(capacity=1024, count=0, write_idx=0, sr=0Hz, igen=0, cgen=-1)"
    )


# -- SignalProcessor ingest --------------------------------------------------


def test_oversized_ingest_keeps_newest_samples_and_shifts_t0(
    caplog: pytest.LogCaptureFixture,
) -> None:
    proc = _processor(sample_rate_hz=4, waveform_seconds=1, fft_n=4)
    samples = np.arange(18, dtype=np.float32).reshape(6, 3)

    with caplog.at_level("WARNING"):
        proc.ingest("c", samples, sample_rate_hz=4, t0_us=1_000_000)

    assert "exceeds buffer capacity 4" in caplog.text
    assert "discarding 2 oldest samples" in caplog.text
    assert proc.buffer_overflow_drops() == 2
    assert proc.intake_stats()["total_ingested_samples"] == 4
    assert proc.latest_sample_xyz("c") == (15.0, 16.0, 17.0)
    proc.compute_metrics("c")
    time_range = proc.latest_analysis_time_range("c")
    assert time_range is not None
    assert time_range.start_s == pytest.approx(1.5)
    assert time_range.end_s == pytest.approx(2.5)
    assert time_range.synced is True


# -- SignalProcessor compute -------------------------------------------------


def test_compute_reuses_metrics_until_new_samples_or_rate_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proc = _processor()
    snapshots = _intercept_compute(proc, monkeypatch)
    proc.ingest("c", _noise(256), sample_rate_hz=200)

    first = proc.compute_metrics("c", sample_rate_hz=200)
    assert proc.compute_metrics("c", sample_rate_hz=200) is first
    assert len(snapshots) == 1

    proc.compute_metrics("c", sample_rate_hz=400)
    assert [s.sample_rate_hz for s in snapshots] == [200, 400]

    proc.ingest("c", _noise(10, seed=1))
    proc.compute_metrics("c")
    assert len(snapshots) == 3
    assert proc.intake_stats()["total_compute_calls"] == 3


def test_compute_clamps_excessive_sample_rate_override(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _processor()
    snapshots = _intercept_compute(proc, monkeypatch)
    proc.ingest("c", np.ones((256, 3), dtype=np.float32), sample_rate_hz=200)

    proc.compute_metrics("c", sample_rate_hz=250_000)

    assert snapshots[0].sample_rate_hz == MAX_SENSOR_SAMPLE_RATE_HZ
    assert proc.latest_sample_rate_hz("c") == MAX_SENSOR_SAMPLE_RATE_HZ


@pytest.mark.parametrize(
    ("ingested", "compute_rate_hz", "expected_fft"),
    [
        pytest.param(400, None, 256, id="fft-block"),
        pytest.param(50, None, None, id="too-few-samples-for-fft"),
        pytest.param(400, 100, 256, id="fft-longer-than-waveform-at-compute-rate"),
    ],
)
def test_compute_snapshot_copies_the_fft_block(
    monkeypatch: pytest.MonkeyPatch,
    ingested: int,
    compute_rate_hz: int | None,
    expected_fft: int | None,
) -> None:
    proc = _processor(sample_rate_hz=200, waveform_seconds=2, fft_n=256)
    snapshots = _intercept_compute(proc, monkeypatch)
    samples = _noise(ingested)
    proc.ingest("c", samples, sample_rate_hz=200)

    proc.compute_metrics("c", sample_rate_hz=compute_rate_hz)

    snapshot = snapshots[0]
    if expected_fft is None:
        assert snapshot.fft_block is None
    else:
        assert snapshot.fft_block is not None
        np.testing.assert_array_equal(snapshot.fft_block, samples[-expected_fft:].T)
        assert not np.shares_memory(snapshot.fft_block, proc._buffers["c"].data)


def test_result_computed_before_flush_is_discarded(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _processor()
    proc.ingest("c", _noise(256), sample_rate_hz=200)
    _intercept_compute(proc, monkeypatch, during_compute=lambda: proc.flush_sensor_buffer("c"))

    proc.compute_metrics("c")

    assert proc.latest_metrics("c") == {}
    assert proc.latest_sample_xyz("c") is None


def test_result_computed_before_evict_and_reconnect_is_discarded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proc = _processor()
    proc.ingest("c", _noise(256), sample_rate_hz=200)

    def _evict_and_reconnect() -> None:
        proc.evict_sensors(set())
        proc.ingest("c", _noise(256, seed=1, scale=10.0), sample_rate_hz=200)

    _intercept_compute(proc, monkeypatch, during_compute=_evict_and_reconnect)
    proc.compute_metrics("c")
    assert proc.latest_metrics("c") == {}

    monkeypatch.undo()
    fresh = proc.compute_metrics("c")
    assert proc.latest_metrics("c") is fresh
    # The reconnected sensor's 10x louder signal, not the evicted one's.
    assert fresh["combined"]["strength_metrics"]["noise_floor_amp_g"] > 1.0


def test_older_result_does_not_overwrite_newer_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _processor()
    proc.ingest("c", _noise(256), sample_rate_hz=200)

    def _ingest_and_compute_newer() -> None:
        monkeypatch.undo()
        proc.ingest("c", _noise(256, seed=1, scale=10.0))
        proc.compute_metrics("c")

    _intercept_compute(proc, monkeypatch, during_compute=_ingest_and_compute_newer)
    stale = proc.compute_metrics("c")

    latest = proc.latest_metrics("c")
    assert latest is not stale
    # The newer, 10x louder signal's metrics survive.
    assert latest["combined"]["strength_metrics"]["noise_floor_amp_g"] > 1.0


def test_compute_all_skips_failing_sensor(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    proc = _processor()
    proc.ingest("bad", _noise(256), sample_rate_hz=200)
    proc.ingest("good", _noise(256, seed=1), sample_rate_hz=200)
    real_compute = proc._metrics.compute

    def _compute(snapshot: MetricsSnapshot) -> MetricsComputationResult:
        if snapshot.sensor_id == "bad":
            raise ValueError("boom")
        return real_compute(snapshot)

    monkeypatch.setattr(proc._metrics, "compute", _compute)
    with caplog.at_level("WARNING"):
        result = proc.compute_all(["bad", "good", "missing"])

    assert set(result) == {"good", "missing"}
    assert result["missing"] == {}
    assert "compute_metrics failed for bad" in caplog.text
    assert proc.intake_stats()["last_compute_all_duration_s"] > 0


def test_spectrum_is_computed_from_the_newest_fft_block() -> None:
    proc = _processor()

    def tone(n: int, hz: float) -> np.ndarray:
        block = np.zeros((n, 3), dtype=np.float32)
        block[:, 0] = 0.5 * np.sin(2 * np.pi * hz * np.arange(n) / 200)
        return block

    # Older samples carry 31.25 Hz; the newest 128-sample FFT block carries 9.375 Hz.
    proc.ingest("c", np.vstack([tone(272, 31.25), tone(128, 9.375)]), sample_rate_hz=200)

    x_spectrum = proc.compute_metrics("c")["x"]
    peaks = axis_peaks_from_spectrum(freq_slice=x_spectrum["freq"], amp_slice=x_spectrum["amp"])
    # The peak frequency is placed between bins, to well within a bin (1.56 Hz).
    assert peaks[0]["hz"] == pytest.approx(9.375, abs=0.05)


@pytest.mark.parametrize("rate_first_seen_by", ["ingest", "compute"])
def test_a_low_rate_sensor_still_fills_an_fft_block(rate_first_seen_by: str) -> None:
    """Firmware can be built for 25 Hz: waveform_seconds of samples (2 s x 25 Hz
    here) is fewer than one FFT block, yet the sensor must still get a spectrum,
    whichever of ingest or compute learns its rate first."""
    proc = _processor()  # fft_n=128, waveform_seconds=2
    rate_hz = 25
    n = 160
    block = np.zeros((n, 3), dtype=np.float32)
    block[:, 0] = 0.5 * np.sin(2 * np.pi * 5.0 * np.arange(n) / rate_hz)

    if rate_first_seen_by == "compute":
        proc.ingest("c", block[:8])
        proc.compute_metrics("c", sample_rate_hz=rate_hz)
        rest = block[8:]
    else:
        rest = block
    for start in range(0, rest.shape[0], 16):
        proc.ingest("c", rest[start : start + 16], sample_rate_hz=rate_hz)

    x_spectrum = proc.compute_metrics("c", sample_rate_hz=rate_hz)["x"]
    peaks = axis_peaks_from_spectrum(freq_slice=x_spectrum["freq"], amp_slice=x_spectrum["amp"])
    assert peaks[0]["hz"] == pytest.approx(5.0, abs=0.1)
    assert proc.buffer_overflow_drops() == 0


def test_a_synced_sensor_back_after_a_gap_longer_than_its_buffer_keeps_streaming() -> None:
    """A Wi-Fi reconnect can take 25 s: more lost samples than the buffer holds.

    The buffer fills with lost (NaN) samples up to its capacity and the new chunk
    lands newest, at its own time.
    """
    processor = _processor()  # 200 Hz, 2 s: a 400-sample buffer
    chunk = _noise(50)
    processor.ingest("s", chunk, sample_rate_hz=200, t0_us=1_000_000_000)
    processor.ingest("s", chunk, sample_rate_hz=200, t0_us=1_025_000_000)

    assert processor.latest_sample_xyz("s") == pytest.approx(tuple(chunk[-1]))
    processor.compute_metrics("s", sample_rate_hz=200)
    time_range = processor.latest_analysis_time_range("s")
    assert time_range is not None
    assert time_range.synced is True
    assert time_range.end_s == pytest.approx(1_025.25)
