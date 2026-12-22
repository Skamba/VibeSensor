"""Live signal processor: per-sensor ring buffers, metrics compute, and spectrum views.

``SignalProcessor`` owns every sensor buffer behind one lock. Compute follows a
snapshot → compute → commit sequence so the lock is held only while copying
samples in and committing results back; the FFT work itself runs unlocked.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING

import numpy as np

from vibesensor.common.recent_counter import RecentCounter
from vibesensor.live.buffers import SensorBuffer
from vibesensor.live.compute import SignalMetricsComputer
from vibesensor.live.models import MetricsSnapshot
from vibesensor.live.order_hearing import LiveSpectrum
from vibesensor.live.payload import build_multi_spectrum_payload

if TYPE_CHECKING:
    from vibesensor.dsp.fft_analysis import FloatArray
    from vibesensor.live.models import ComputedMetrics
    from vibesensor.live.payload_types import IntakeStatsPayload, SpectraPayload

LOGGER = logging.getLogger(__name__)


class SignalProcessor:
    """Processes raw accelerometer frames into vibration-strength metrics."""

    def __init__(
        self,
        sample_rate_hz: int,
        waveform_seconds: int,
        fft_n: int,
        spectrum_min_hz: float = 0.0,
        spectrum_max_hz: float = 200.0,
        accel_scale_g_per_lsb: float | None = None,
    ) -> None:
        self._sample_rate_hz = sample_rate_hz
        self._waveform_seconds = waveform_seconds
        self._fft_n = fft_n
        self._accel_scale_g_per_lsb = accel_scale_g_per_lsb
        self._metrics = SignalMetricsComputer(
            fft_n=fft_n, spectrum_min_hz=spectrum_min_hz, spectrum_max_hz=spectrum_max_hz
        )
        self._lock = threading.Lock()
        self._buffers: dict[str, SensorBuffer] = {}
        self._next_buffer_epoch = 0
        self._intake_stats: IntakeStatsPayload = {
            "total_ingested_samples": 0,
            "total_compute_calls": 0,
            "last_compute_duration_s": 0.0,
            "last_compute_all_duration_s": 0.0,
            "last_ingest_duration_s": 0.0,
        }
        self._buffer_overflow_drops = 0
        self._recent_buffer_overflow_drops = RecentCounter()

    # -- ingest --------------------------------------------------------------

    def flush_sensor_buffer(self, sensor_id: str, *, reason: str = "sensor reset") -> None:
        """Discard all stored samples and computed state for *sensor_id*."""
        with self._lock:
            buf = self._buffers.get(sensor_id)
            if buf is None:
                return
            buf.reset()
        LOGGER.info("Flushed signal buffer for sensor %s (%s)", sensor_id, reason)

    def ingest(
        self,
        sensor_id: str,
        samples: np.ndarray,
        sample_rate_hz: int | None = None,
        t0_us: int | None = None,
    ) -> None:
        """Append an ``(N, 3)`` sample chunk (raw LSB or g) to *sensor_id*'s buffer."""
        t_start = time.monotonic()
        if samples.size == 0:
            return
        chunk: FloatArray = np.asarray(samples, dtype=np.float32)
        if self._accel_scale_g_per_lsb is not None:
            chunk = chunk * np.float32(self._accel_scale_g_per_lsb)
        if chunk.ndim != 2 or chunk.shape[1] != 3:
            LOGGER.warning(
                "Dropping malformed sample chunk for %s with shape %s",
                sensor_id,
                chunk.shape,
            )
            return

        with self._lock:
            buf = self._buffers.get(sensor_id)
            if buf is None:
                buf = self._create_buffer_locked(sensor_id)
            self._apply_sample_rate_locked(buf, sample_rate_hz)
            buf.last_ingest_mono_s = time.monotonic()
            dropped = max(0, int(chunk.shape[0]) - buf.capacity)
            if dropped:
                LOGGER.warning(
                    "Sample chunk for %s exceeds buffer capacity %d; discarding %d oldest "
                    "samples from the incoming batch",
                    sensor_id,
                    buf.capacity,
                    dropped,
                )
                chunk = chunk[dropped:]
                effective_rate_hz = buf.sample_rate_hz or self._sample_rate_hz
                if t0_us is not None and t0_us > 0 and effective_rate_hz > 0:
                    t0_us = int(t0_us) + (dropped * 1_000_000) // effective_rate_hz
            buf.append(chunk, t0_us=t0_us)
            self._intake_stats["total_ingested_samples"] += int(chunk.shape[0])
            self._buffer_overflow_drops += dropped
            self._recent_buffer_overflow_drops.add(dropped, t_start)
            self._intake_stats["last_ingest_duration_s"] = time.monotonic() - t_start

    def _apply_sample_rate_locked(self, buf: SensorBuffer, sample_rate_hz: int | None) -> None:
        # Ingest and compute both learn rates; either one must resize the buffer.
        if (
            sample_rate_hz is not None
            and sample_rate_hz > 0
            and buf.set_sample_rate(sample_rate_hz)
        ):
            buf.resize(self._buffer_capacity(buf.sample_rate_hz))

    def _buffer_capacity(self, sample_rate_hz: int) -> int:
        """Samples a sensor's buffer holds: ``waveform_seconds`` of them, never
        fewer than one FFT block, or a low-rate sensor never gets a spectrum."""
        return max(sample_rate_hz * self._waveform_seconds, self._fft_n)

    def _create_buffer_locked(self, sensor_id: str) -> SensorBuffer:
        capacity = self._buffer_capacity(self._sample_rate_hz)
        buf = SensorBuffer(
            data=np.zeros((3, capacity), dtype=np.float32),
            capacity=capacity,
            buffer_epoch=self._next_buffer_epoch,
        )
        self._next_buffer_epoch += 1
        self._buffers[sensor_id] = buf
        return buf

    def evict_sensors(self, keep_sensor_ids: set[str]) -> None:
        """Drop buffers for sensors not in *keep_sensor_ids*.

        In-flight compute for an evicted sensor cannot commit: a later buffer for
        the same id gets a new epoch.
        """
        with self._lock:
            for sensor_id in [cid for cid in self._buffers if cid not in keep_sensor_ids]:
                del self._buffers[sensor_id]

    # -- compute -------------------------------------------------------------

    def compute_metrics(
        self, sensor_id: str, sample_rate_hz: int | None = None
    ) -> ComputedMetrics | None:
        """Compute (or return the already computed) metrics of *sensor_id*'s newest samples."""
        with self._lock:
            buf = self._buffers.get(sensor_id)
            if buf is None or buf.count == 0:
                return None
            self._apply_sample_rate_locked(buf, sample_rate_hz)
            rate_hz = buf.sample_rate_hz or self._sample_rate_hz
            if buf.latest is not None:
                latest = buf.latest.snapshot
                if (latest.ingest_generation, latest.sample_rate_hz) == (
                    buf.ingest_generation,
                    rate_hz,
                ):
                    return buf.latest
            snapshot = MetricsSnapshot(
                sensor_id=sensor_id,
                sample_rate_hz=rate_hz,
                fft_block=buf.copy_latest(self._fft_n) if buf.count >= self._fft_n else None,
                time_range=buf.newest_time_range(self._fft_n, rate_hz),
                ingest_generation=buf.ingest_generation,
                buffer_epoch=buf.buffer_epoch,
                reset_generation=buf.reset_generation,
            )

        metrics = self._metrics.compute(snapshot)

        with self._lock:
            buf = self._buffers.get(sensor_id)
            if buf is not None:
                buf.commit(metrics)
            self._intake_stats["last_compute_duration_s"] = metrics.duration_s
            self._intake_stats["total_compute_calls"] += 1
        return metrics

    def compute_all(
        self, sensor_ids: list[str], sample_rates_hz: dict[str, int] | None = None
    ) -> None:
        """Compute each sensor's metrics serially; failing sensors are logged and skipped."""
        rates = sample_rates_hz or {}
        started = time.monotonic()
        for sensor_id in sensor_ids:
            try:
                self.compute_metrics(sensor_id, sample_rate_hz=rates.get(sensor_id))
            except (ValueError, ArithmeticError, np.exceptions.DTypePromotionError):
                LOGGER.warning("compute_metrics failed for %s; skipping.", sensor_id, exc_info=True)
        with self._lock:
            self._intake_stats["last_compute_all_duration_s"] = time.monotonic() - started

    # -- reads ---------------------------------------------------------------

    def multi_spectrum_payload(self, sensor_ids: list[str]) -> SpectraPayload:
        """Return the live ``spectra`` payload for *sensor_ids*."""
        with self._lock:
            return build_multi_spectrum_payload(self._buffers, sensor_ids)

    def latest_spectra(self, sensor_ids: list[str]) -> dict[str, LiveSpectrum]:
        """Each of *sensor_ids*' latest combined spectrum and peaks, for the live order reads."""
        spectra: dict[str, LiveSpectrum] = {}
        with self._lock:
            for sensor_id in sensor_ids:
                buf = self._buffers.get(sensor_id)
                latest = buf.latest if buf is not None else None
                if buf is None or latest is None or latest.spectrum is None:
                    continue
                strength = latest.spectrum.strength
                spectra[sensor_id] = LiveSpectrum(
                    generation=buf.spectrum_generation,
                    spectrum=latest.spectrum.combined,
                    window_s=self._fft_n / latest.snapshot.sample_rate_hz,
                    # The ranked peaks a recorded sample keeps, for the fixed tones.
                    peaks=tuple((peak["hz"], peak["amp"]) for peak in strength["top_peaks"]),
                    floor_amp_g=strength["noise_floor_amp_g"],
                )
        return spectra

    def latest_sample_xyz(self, sensor_id: str) -> tuple[float, float, float] | None:
        with self._lock:
            buf = self._buffers.get(sensor_id)
            if buf is None or buf.count == 0:
                return None
            idx = (buf.write_idx - 1) % buf.capacity
            return (float(buf.data[0, idx]), float(buf.data[1, idx]), float(buf.data[2, idx]))

    def latest_sample_rate_hz(self, sensor_id: str) -> int | None:
        with self._lock:
            buf = self._buffers.get(sensor_id)
            rate = int(buf.sample_rate_hz or 0) if buf is not None else 0
        return rate if rate > 0 else None

    def latest_metrics(self, sensor_id: str) -> ComputedMetrics | None:
        with self._lock:
            buf = self._buffers.get(sensor_id)
            return buf.latest if buf is not None else None

    def sensors_with_recent_data(self, sensor_ids: list[str], max_age_s: float = 3.0) -> list[str]:
        """Return the subset of *sensor_ids* that received samples within *max_age_s*."""
        now = time.monotonic()
        with self._lock:
            return [
                cid
                for cid in sensor_ids
                if (buf := self._buffers.get(cid)) is not None
                and buf.last_ingest_mono_s > 0
                and (now - buf.last_ingest_mono_s) <= max_age_s
            ]

    def intake_stats(self) -> IntakeStatsPayload:
        with self._lock:
            return self._intake_stats.copy()

    def buffer_overflow_drops(self) -> int:
        with self._lock:
            return self._buffer_overflow_drops

    def recent_buffer_overflow_drops(self, now_mono: float | None = None) -> int:
        """Samples discarded for buffer overflow in the recent window."""
        with self._lock:
            return self._recent_buffer_overflow_drops.total(
                time.monotonic() if now_mono is None else now_mono
            )
