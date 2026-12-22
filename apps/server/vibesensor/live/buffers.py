"""Per-sensor ring buffer for live accelerometer data.

``SensorBuffer`` holds one sensor's circular sample buffer (a sample lost on the
way is NaN, so every sample keeps its place in time), its latest computed
metrics, and the generation counters used to discard stale compute
results and reuse cached payloads. All methods assume the caller holds the
owning :class:`~vibesensor.live.processor.SignalProcessor` lock.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

from vibesensor.dsp.fft_analysis import FloatArray
from vibesensor.live.models import AnalysisTimeRange, ComputedMetrics
from vibesensor.live.payload_types import SpectrumSeriesPayload

LOGGER = logging.getLogger(__name__)

MAX_SENSOR_SAMPLE_RATE_HZ = 4096
_MAX_SAMPLES_SINCE_T0 = 2**28


@dataclass(slots=True, eq=False, repr=False)
class SensorBuffer:
    """Ring-buffer accumulator for a single ESP32 sensor's raw accelerometer data."""

    data: np.ndarray
    capacity: int
    buffer_epoch: int = 0
    reset_generation: int = 0
    write_idx: int = 0
    count: int = 0
    sample_rate_hz: int = 0
    latest: ComputedMetrics | None = None
    last_ingest_mono_s: float = 0.0
    # Sensor-clock timestamp (µs) of the most recent ingested frame.
    # After CMD_SYNC_CLOCK this is server-relative and comparable across sensors.
    last_t0_us: int = 0
    # Number of samples ingested since last_t0_us was recorded.  Used to
    # back-compute the timestamp of the oldest sample in the analysis window.
    samples_since_t0: int = 0
    # Generation counters: reset_generation invalidates in-flight compute work
    # across buffer flushes, ingest_generation increments on new samples, and
    # spectrum_generation tells one computed spectrum from the next.
    ingest_generation: int = 0
    spectrum_generation: int = 0
    # The live payload of the latest spectrum, once it has been sent.
    cached_payload: SpectrumSeriesPayload | None = None

    def reset(self) -> None:
        """Discard all samples and computed state; in-flight compute results become stale."""
        self.data[:] = 0.0
        self.reset_generation += 1
        self.write_idx = 0
        self.count = 0
        self.last_t0_us = 0
        self.samples_since_t0 = 0
        self.latest = None
        self.cached_payload = None
        self.ingest_generation += 1

    def copy_latest(self, n: int) -> FloatArray:
        """Return a ``(3, n)`` copy of the newest *n* samples in chronological order."""
        if n <= 0 or self.count == 0:
            return np.empty((3, 0), dtype=np.float32)
        n = min(n, self.count)
        start = (self.write_idx - n) % self.capacity
        if start + n <= self.capacity:
            return self.data[:, start : start + n].copy()
        first = self.capacity - start
        return np.concatenate((self.data[:, start:], self.data[:, : n - first]), axis=1)

    def resize(self, new_capacity: int) -> None:
        """Change capacity, keeping the newest samples."""
        new_capacity = max(1, int(new_capacity))
        if new_capacity == self.capacity:
            return
        latest = self.copy_latest(min(self.count, new_capacity))
        resized: FloatArray = np.zeros((3, new_capacity), dtype=np.float32)
        if latest.size:
            resized[:, : latest.shape[1]] = latest
        self.data = resized
        self.capacity = new_capacity
        self.write_idx = latest.shape[1] % new_capacity
        self.count = min(latest.shape[1], new_capacity)

    def set_sample_rate(self, sample_rate_hz: int) -> bool:
        """Apply a sensor-reported sample rate clamped to ``[1, MAX_SENSOR_SAMPLE_RATE_HZ]``.

        Returns whether the rate changed, so the owner can resize the buffer.
        """
        requested = int(sample_rate_hz)
        rate = max(1, min(MAX_SENSOR_SAMPLE_RATE_HZ, requested))
        if rate != requested:
            LOGGER.warning(
                "Clamped sensor sample_rate_hz from %d to %d to bound buffer growth",
                requested,
                rate,
            )
        if rate == self.sample_rate_hz:
            return False
        self.sample_rate_hz = rate
        return True

    def append(self, chunk: FloatArray, *, t0_us: int | None) -> None:
        """Write an ``(N, 3)`` chunk (``N <= capacity``) and advance the sensor-clock anchor.

        A chunk stamped later than the previous one ends leaves the samples of
        the frames lost in between as NaN: each sample keeps its place in time.
        """
        lost = self._lost_samples_before(t0_us)
        if lost:
            self._write(np.full((lost, 3), np.nan, dtype=np.float32))
        self._write(chunk)
        sample_count = int(chunk.shape[0])
        if t0_us is not None and t0_us > 0 and int(t0_us) > self.last_t0_us:
            self.last_t0_us = int(t0_us)
            self.samples_since_t0 = sample_count
        else:
            self.samples_since_t0 = min(
                self.samples_since_t0 + sample_count,
                _MAX_SAMPLES_SINCE_T0,
            )
        self.ingest_generation += 1

    def _lost_samples_before(self, t0_us: int | None) -> int:
        """Samples lost between the newest sample and a chunk stamped *t0_us* (at most capacity)."""
        if t0_us is None or self.last_t0_us <= 0 or self.sample_rate_hz <= 0:
            return 0
        expected_us = self.last_t0_us + self.samples_since_t0 * 1_000_000 / self.sample_rate_hz
        lost = round((int(t0_us) - expected_us) * self.sample_rate_hz / 1_000_000)
        return max(0, min(lost, self.capacity))

    def _write(self, chunk: FloatArray) -> None:
        sample_count = int(chunk.shape[0])
        capacity = self.capacity
        end = self.write_idx + sample_count
        if end <= capacity:
            self.data[:, self.write_idx : end] = chunk.T
        else:
            first = capacity - self.write_idx
            self.data[:, self.write_idx :] = chunk[:first].T
            self.data[:, : end % capacity] = chunk[first:].T
        self.write_idx = end % capacity
        self.count = min(capacity, self.count + sample_count)

    def commit(self, metrics: ComputedMetrics) -> bool:
        """Store *metrics* unless the buffer was reset, replaced, or already has newer ones."""
        snapshot = metrics.snapshot
        if (snapshot.buffer_epoch, snapshot.reset_generation) != (
            self.buffer_epoch,
            self.reset_generation,
        ):
            return False
        if (
            self.latest is not None
            and snapshot.ingest_generation < self.latest.snapshot.ingest_generation
        ):
            return False
        self.latest = metrics
        self.spectrum_generation += 1
        self.cached_payload = None
        return True

    def newest_time_range(self, sample_count: int, sample_rate_hz: int) -> AnalysisTimeRange:
        """The time the newest *sample_count* samples (fewer when it holds fewer) span.

        From the sensor's own timestamps once ``CMD_SYNC_CLOCK`` has put them
        on the server's clock, else from when the newest frame arrived.
        """
        synced = self.last_t0_us > 0
        if synced:
            # last_t0_us marks the first of the samples_since_t0 newest samples.
            since_t0_us = (self.samples_since_t0 * 1_000_000) // sample_rate_hz
            end_s = (self.last_t0_us + since_t0_us) / 1_000_000
        else:
            end_s = self.last_ingest_mono_s
        start_s = end_s - min(self.count, sample_count) / sample_rate_hz
        return AnalysisTimeRange(
            start_s=start_s, end_s=end_s, synced=synced, centre_s=(start_s + end_s) / 2.0
        )
