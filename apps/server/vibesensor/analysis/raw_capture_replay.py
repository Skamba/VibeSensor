"""Rebuild a run's sample strengths from its raw capture (the raw replay)."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from collections.abc import Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from itertools import batched
from math import nan
from typing import cast

import numpy as np
import numpy.typing as npt
from numpy.lib.stride_tricks import as_strided

from vibesensor.analysis.raw_replay_coverage import (
    WindowOutcome,
    raw_replay_metadata,
    raw_replay_warnings,
)
from vibesensor.dsp.constants import SPECTRUM_MAX_HZ, SPECTRUM_MIN_HZ
from vibesensor.dsp.fft_analysis import SpectralAnalysisComputer
from vibesensor.dsp.vibration_strength import StrengthRows
from vibesensor.dsp.window_spectrum import WindowSpectrum
from vibesensor.recording.raw_capture import RawCaptureSensorData, RawRunCapture
from vibesensor.recording.raw_capture_timeline import (
    RawSensorTimeline,
    assemble_raw_window_samples,
    build_raw_sensor_timeline,
    contiguous_raw_window_starts,
    resolve_raw_window_end_time,
)
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sample_columns import SampleColumns, rows_of_groups
from vibesensor.recording.sample_peaks import SamplePeaks
from vibesensor.summary.analysis_metadata import AnalysisMetadataPayload
from vibesensor.summary.contracts import SummaryWarningResponse

__all__ = ["RawReplayResult", "replay_raw_windows"]

type WindowMean = tuple[float, float, float]

# Raw windows whose strengths are taken together: enough to share the per-call
# cost of the strength pipeline, few enough to hold little memory.
_WINDOWS_PER_BATCH = 128
# Raw windows whose spectra an FFT thread computes at once
# (``combined_spectra``). On the Pi 3 A+ larger chunks gain nothing and hold
# more memory (docs/multithreading_performance.md).
_WINDOWS_PER_FFT = 64
# The most a chunk's windows may span, as the bytes of the strided view of
# every window there, to be gathered in one step: well within what numpy
# allows a view on a 32-bit system (the Pi's).
_MAX_GATHER_VIEW_BYTES = 1 << 30
# Threads computing the spectra, and chunks queued for them: enough to keep
# them busy. Since the strengths are taken as columns, one FFT thread is what
# the replay waits on; a second one takes 1.7 s off a 30-minute drive's
# replay on the Pi 3 A+ for ~6 MB (docs/multithreading_performance.md).
_FFT_WORKERS = 2
_FFT_CHUNKS_AHEAD = 3


@dataclass(frozen=True, slots=True)
class RawReplayResult:
    """The samples the replay rebuilt, and how much of the run the raw capture covered.

    The replay rebuilds a sample's strength fields in place; ``rebuilt`` says
    which samples it rebuilt, and ``peaks`` holds their peaks (none for the
    others, whose stored peaks stand).
    """

    # The ``raw_*`` part of the stored analysis metadata, and its warnings.
    metadata: AnalysisMetadataPayload
    warnings: list[SummaryWarningResponse]
    peaks: SamplePeaks
    rebuilt: npt.NDArray[np.bool_]
    # Each sample's window mean per axis (its 0 Hz part: gravity and the car's
    # own acceleration), in g (counts when the run has no scale); None without
    # a complete raw window.
    window_means: list[WindowMean | None]


@dataclass(frozen=True, slots=True)
class _SensorRequests:
    """One sensor's samples whose raw window is looked for, and when each window ends."""

    timeline: RawSensorTimeline
    sensor_data: RawCaptureSensorData
    sample_rate_hz: int
    rows: npt.NDArray[np.intp]
    # On the sensor's clock (``_requested_end_us``); NaN without a sample time.
    requested_end_us: npt.NDArray[np.float64]
    # What a complete window still leaves to doubt: a sample rate other than the
    # capture's, or a window placed by the sample time alone.
    rate_mismatch: npt.NDArray[np.bool_]
    by_sample_time: npt.NDArray[np.bool_]


@dataclass(frozen=True, slots=True)
class _RawWindow:
    """A complete raw window (of sample *row*), its spectrum still to be computed.

    Where its samples start in the sensor's raw buffer, or (-1) the ``(N, 3)``
    counts assembled from its segments where they do not follow on there.
    """

    row: int
    # Counted when its spectrum has analysis bins (``_SensorRequests``).
    doubt: WindowOutcome | None
    raw_start: int
    samples_i16: npt.NDArray[np.int16] | None = None


@dataclass(frozen=True, slots=True)
class _WindowSpectra:
    """Each window's spectrum as a row (``None``: no analysis bins), its last and mean reading."""

    spectra: npt.NDArray[np.float32] | None
    # ``(N, 3)``.
    last_xyz: npt.NDArray[np.float32]
    mean_xyz: list[tuple[float, float, float]]


class _RebuiltPeaks:
    """The samples the replay rebuilds, and their peaks, gathered as it rebuilds them."""

    __slots__ = ("amp", "hz", "local_floor_amp_g", "rebuilt", "rows")

    def __init__(self, size: int) -> None:
        self.rebuilt = np.zeros(size, dtype=np.bool_)
        self.rows: list[npt.NDArray[np.intp]] = []
        self.hz: list[npt.NDArray[np.float64]] = []
        self.amp: list[npt.NDArray[np.float64]] = []
        self.local_floor_amp_g: list[npt.NDArray[np.float64]] = []

    def add(self, indexes: npt.NDArray[np.intp], strengths: StrengthRows) -> None:
        """Samples *indexes* rebuilt, with the peaks of *strengths*' rows in turn.

        Those of finite frequency and amplitude over 0; NaN for a local floor
        that is not finite.
        """
        self.rebuilt[indexes] = True
        hz, amp = strengths.peak_hz, strengths.peak_amp
        kept = np.isfinite(hz) & np.isfinite(amp) & (hz > 0) & (amp > 0)
        local_floor = strengths.peak_local_floor_amp_g[kept]
        self.rows.append(indexes[strengths.peak_row[kept]])
        self.hz.append(hz[kept])
        self.amp.append(amp[kept])
        self.local_floor_amp_g.append(np.where(np.isfinite(local_floor), local_floor, nan))

    def peaks(self) -> SamplePeaks:
        size = int(self.rebuilt.size)
        if not self.rows:
            return SamplePeaks.none(size)
        return SamplePeaks.of_peaks(
            np.concatenate(self.rows),
            np.concatenate(self.hz),
            np.concatenate(self.amp),
            np.concatenate(self.local_floor_amp_g),
            size,
        )


def replay_raw_windows(
    *,
    samples: SampleColumns,
    metadata: RunMetadata,
    raw_capture: RawRunCapture | None,
) -> RawReplayResult:
    """Rebuild each sample's strength from its raw window, where it has a complete one.

    A rebuilt sample's strength fields (its last reading per axis, strength,
    bucket, peak and floor amplitude, and spectrum) are set in place; its
    peaks are the result's. A sample without a complete raw window keeps its
    stored ones.
    """
    fft_n = int(metadata.fft_window_size_samples or 0)
    if raw_capture is None or fft_n <= 0:
        timelines: list[RawSensorTimeline] = []
        outcomes = Counter({WindowOutcome.MISSING: len(samples)})
        peaks = _RebuiltPeaks(len(samples))
        window_means: list[WindowMean | None] = [None] * len(samples)
    else:
        replay = _Replay(samples, raw_capture, fft_n, metadata.accel_scale_g_per_lsb)
        replay.run()
        timelines = list(replay.timelines.values())
        outcomes, peaks, window_means = replay.outcomes, replay.peaks, replay.window_means
    replay_metadata = raw_replay_metadata(
        outcomes=outcomes,
        window_count=len(samples),
        raw_capture=raw_capture,
        timelines=timelines,
    )
    return RawReplayResult(
        metadata=replay_metadata,
        warnings=raw_replay_warnings(replay_metadata, raw_capture),
        peaks=peaks.peaks(),
        rebuilt=peaks.rebuilt,
        window_means=window_means,
    )


class _Replay:
    """One run's replay: the samples it rebuilds, and what became of each raw window.

    Sensor by sensor, the windows are found in the raw capture all at once
    (``contiguous_raw_window_starts``; one at a time only where a window is
    incomplete or in pieces). Their spectra are computed ``_WINDOWS_PER_FFT``
    at a time on ``_FFT_WORKERS`` threads (``combined_spectra``, most of whose
    work runs with the GIL released), while this thread takes the finished spectra's
    strengths ``_WINDOWS_PER_BATCH`` at a time. Each result is the one the
    window has on its own.
    """

    def __init__(
        self,
        samples: SampleColumns,
        raw_capture: RawRunCapture,
        fft_n: int,
        accel_scale_g_per_lsb: float | None,
    ) -> None:
        self.timelines = {
            sensor.manifest.sensor_id: build_raw_sensor_timeline(
                raw_capture, sensor_id=sensor.manifest.sensor_id
            )
            for sensor in raw_capture.sensors
        }
        self.outcomes: Counter[WindowOutcome] = Counter()
        self.peaks = _RebuiltPeaks(len(samples))
        self.window_means: list[WindowMean | None] = [None] * len(samples)
        self._samples = samples
        self._raw_capture = raw_capture
        self._fft_n = fft_n
        self._accel_scale_g_per_lsb = accel_scale_g_per_lsb
        self._fft_computer = SpectralAnalysisComputer(
            fft_n=fft_n, spectrum_min_hz=SPECTRUM_MIN_HZ, spectrum_max_hz=SPECTRUM_MAX_HZ
        )
        # Each sample rate's spectra, kept together as the rows of one array
        # (``WindowSpectrum.rows``), and how many rows are filled. Rows are taken
        # in turn, so only those filled take up memory.
        self._spectra: dict[int, npt.NDArray[np.float32]] = {}
        self._filled: Counter[int] = Counter()
        # Each sample rate's samples whose strength is still to be taken: those
        # of its last filled rows, in order.
        self._pending: dict[int, list[int]] = defaultdict(list)
        self._in_flight: deque[tuple[int, Sequence[_RawWindow], Future[_WindowSpectra]]] = deque()

    def run(self) -> None:
        with ThreadPoolExecutor(
            max_workers=_FFT_WORKERS, thread_name_prefix="raw-replay-fft"
        ) as pool:
            for sensor in self._sensor_requests():
                for chunk in batched(
                    self._complete_windows(sensor), _WINDOWS_PER_FFT, strict=False
                ):
                    self._submit(pool, sensor, chunk)
            while self._in_flight:
                self._take_oldest()
        for sample_rate_hz, waiting in self._pending.items():
            if waiting:
                self._take_strengths(sample_rate_hz)

    def _sensor_requests(self) -> list[_SensorRequests]:
        """Each sensor's samples whose raw window is looked for, in the order their first comes."""
        samples = self._samples
        sensor_id_of, sensor_ids = samples.sensor_ids()
        found: list[_SensorRequests] = []
        for sensor_id, rows in zip(
            sensor_ids, rows_of_groups(sensor_id_of, len(sensor_ids)), strict=True
        ):
            sensor_data = self._raw_capture.sensor_data(sensor_id)
            if sensor_data is None or sensor_data.manifest.sample_rate_hz <= 0:
                self.outcomes[WindowOutcome.MISSING] += rows.size
                continue
            sample_rate_hz = int(sensor_data.manifest.sample_rate_hz)
            stored_rates = samples.sample_rate_hz[rows]
            mismatch = (stored_rates > 0) & (stored_rates != sample_rate_hz)
            if sensor_data.manifest.sample_rate_unverified:
                # Nothing says which of the two rates is right.
                self.outcomes[WindowOutcome.MISSING] += int(np.count_nonzero(mismatch))
                self.outcomes[WindowOutcome.RATE_MISMATCH] += int(np.count_nonzero(mismatch))
                rows, mismatch = rows[~mismatch], mismatch[~mismatch]
                if not rows.size:
                    continue
            timeline = self.timelines[sensor_id]
            requested_end_us, by_sample_time = _requested_end_us(
                timeline=timeline, samples=samples, rows=rows
            )
            found.append(
                _SensorRequests(
                    timeline=timeline,
                    sensor_data=sensor_data,
                    sample_rate_hz=sample_rate_hz,
                    rows=rows,
                    requested_end_us=requested_end_us,
                    rate_mismatch=mismatch,
                    by_sample_time=by_sample_time,
                )
            )
        found.sort(key=lambda sensor: int(sensor.rows[0]))
        return found

    def _complete_windows(self, sensor: _SensorRequests) -> Iterator[_RawWindow]:
        """*sensor*'s complete raw windows, in sample order; every window's outcome is counted."""
        raw_starts = contiguous_raw_window_starts(
            timeline=sensor.timeline,
            requested_end_us=sensor.requested_end_us,
            sample_count=self._fft_n,
        )
        for position, (row, raw_start) in enumerate(
            zip(sensor.rows.tolist(), raw_starts.tolist(), strict=True)
        ):
            counts = None
            if raw_start < 0:
                counts = self._segmented_window(sensor, float(sensor.requested_end_us[position]))
                if counts is None:
                    continue
            self.outcomes[WindowOutcome.COMPLETE] += 1
            doubt = None
            if sensor.rate_mismatch[position]:
                doubt = WindowOutcome.RATE_MISMATCH
            elif sensor.by_sample_time[position]:
                doubt = WindowOutcome.TIMING_FALLBACK
            yield _RawWindow(row=row, doubt=doubt, raw_start=raw_start, samples_i16=counts)

    def _segmented_window(
        self, sensor: _SensorRequests, requested_end_us: float
    ) -> npt.NDArray[np.int16] | None:
        """The ``(N, 3)`` counts of a window in pieces, or None when it is not complete."""
        if np.isnan(requested_end_us):
            self.outcomes[WindowOutcome.MISSING] += 1
            return None
        window = resolve_raw_window_end_time(
            timeline=sensor.timeline, requested_end_us=requested_end_us, sample_count=self._fft_n
        )
        if window.coverage_state != "complete":
            self.outcomes[WindowOutcome(window.coverage_state)] += 1
            return None
        counts = assemble_raw_window_samples(
            sensor_data=sensor.sensor_data, segments=window.segments
        )
        if counts.shape[0] != self._fft_n:
            self.outcomes[WindowOutcome.PARTIAL] += 1
            return None
        return counts

    def _submit(
        self, pool: ThreadPoolExecutor, sensor: _SensorRequests, chunk: Sequence[_RawWindow]
    ) -> None:
        spectra = pool.submit(
            _window_spectra,
            chunk,
            sensor.sensor_data,
            sensor.sample_rate_hz,
            self._fft_computer,
            self._fft_n,
            self._accel_scale_g_per_lsb,
        )
        self._in_flight.append((sensor.sample_rate_hz, chunk, spectra))
        while len(self._in_flight) > _FFT_CHUNKS_AHEAD:
            self._take_oldest()

    def _take_oldest(self) -> None:
        """Keep the oldest chunk's spectra; its samples' strengths follow a batch at a time."""
        sample_rate_hz, chunk, future = self._in_flight.popleft()
        computed = future.result()
        samples = self._samples
        indexes = np.array([window.row for window in chunk], dtype=np.intp)
        samples.accel_x_g[indexes] = computed.last_xyz[:, 0]
        samples.accel_y_g[indexes] = computed.last_xyz[:, 1]
        samples.accel_z_g[indexes] = computed.last_xyz[:, 2]
        for window, mean_xyz in zip(chunk, computed.mean_xyz, strict=True):
            self.window_means[window.row] = mean_xyz
        if computed.spectra is None:
            # The sample rate leaves the spectrum no analysis bins: no strength, no peaks.
            self.outcomes[WindowOutcome.NO_FFT_BINS] += len(chunk)
            samples.vibration_strength_db[indexes] = nan
            samples.strength_bucket_of[indexes] = -1
            samples.strength_peak_amp_g[indexes] = nan
            samples.strength_floor_amp_g[indexes] = nan
            self.peaks.rebuilt[indexes] = True
            return
        freq_hz = self._fft_computer.freq_slice(sample_rate_hz)
        if sample_rate_hz not in self._spectra:
            self._spectra[sample_rate_hz] = np.empty((len(samples), freq_hz.size), dtype=np.float32)
        rows = self._spectra[sample_rate_hz]
        first = self._filled[sample_rate_hz]
        rows[first : first + len(chunk)] = computed.spectra
        self._filled[sample_rate_hz] += len(chunk)
        for row, window in enumerate(chunk, start=first):
            samples.spectra[window.row] = WindowSpectrum(
                freq_hz=freq_hz, amp_g=rows[row], rows=rows, row=row
            )
            if window.doubt is not None:
                self.outcomes[window.doubt] += 1
        waiting = self._pending[sample_rate_hz]
        waiting.extend(indexes.tolist())
        while len(waiting) >= _WINDOWS_PER_BATCH:
            self._take_strengths(sample_rate_hz)

    def _take_strengths(self, sample_rate_hz: int) -> None:
        """Take the strengths of the first ``_WINDOWS_PER_BATCH`` (at most) pending samples."""
        waiting = self._pending[sample_rate_hz]
        first = self._filled[sample_rate_hz] - len(waiting)
        count = min(len(waiting), _WINDOWS_PER_BATCH)
        indexes = np.array(waiting[:count], dtype=np.intp)
        del waiting[:count]
        strengths = self._fft_computer.combined_strengths(
            self._spectra[sample_rate_hz][first : first + count], sample_rate_hz
        )
        self.peaks.add(indexes, strengths)
        _set_strengths(self._samples, indexes, strengths)


def _window_spectra(
    windows: Sequence[_RawWindow],
    sensor_data: RawCaptureSensorData,
    sample_rate_hz: int,
    fft_computer: SpectralAnalysisComputer,
    fft_n: int,
    accel_scale_g_per_lsb: float | None,
) -> _WindowSpectra:
    """The spectra of one sensor's raw *windows*, all at once (``combined_spectra``).

    Each window is laid out as the live tick's FFT block, three axes each
    contiguous, so each spectrum is the one the live tick computes for it.
    """
    # Always _WINDOWS_PER_FFT blocks, a short chunk's last ones zero: every
    # chunk goes through the one FFT plan, rather than one more held per size.
    padded = np.zeros((max(len(windows), _WINDOWS_PER_FFT), 3, fft_n), dtype=np.float32)
    blocks = padded[: len(windows)]
    raw_samples = sensor_data.samples_i16
    # Counts to g as the live tick has them, in one step: int16 to float32 is
    # exact, then the same float32 product.
    scale = (
        np.float32(accel_scale_g_per_lsb)
        if accel_scale_g_per_lsb is not None and accel_scale_g_per_lsb > 0
        else None
    )
    raw_starts = [window.raw_start for window in windows]
    first = min(raw_starts)
    span = max(raw_starts) - first + 1
    if first >= 0 and span * 3 * fft_n * raw_samples.itemsize <= _MAX_GATHER_VIEW_BYTES:
        # One slice of the raw buffer each, gathered in one step (each step
        # this thread takes waits for the GIL while the replay runs Python).
        counts = as_strided(
            raw_samples[first:],
            shape=(span, 3, fft_n),
            strides=(raw_samples.strides[0], raw_samples.strides[1], raw_samples.strides[0]),
            writeable=False,
        )[np.array(raw_starts, dtype=np.intp) - first]
        if scale is None:
            blocks[...] = counts
        else:
            np.multiply(counts, scale, out=blocks)
    else:
        for block, window in zip(blocks, windows, strict=True):
            window_counts = (
                raw_samples[window.raw_start : window.raw_start + fft_n].T
                if window.samples_i16 is None
                else window.samples_i16.T
            )
            if scale is None:
                block[...] = window_counts
            else:
                np.multiply(window_counts, scale, out=block)
    # A copy: the FFT overwrites the blocks.
    last_xyz = blocks[:, :, -1].copy()
    means = np.mean(padded, axis=2, keepdims=True)
    mean_xyz = [tuple(mean) for mean in means[: len(windows), :, 0].tolist()]
    spectra = fft_computer.combined_spectra(padded, sample_rate_hz, means=means)
    if spectra is not None:
        spectra = spectra[: len(windows)]
    return _WindowSpectra(
        spectra=spectra,
        last_xyz=last_xyz,
        mean_xyz=cast("list[tuple[float, float, float]]", mean_xyz),
    )


def _set_strengths(
    samples: SampleColumns, rows: npt.NDArray[np.intp], strengths: StrengthRows
) -> None:
    """Set samples *rows*' strength fields from *strengths*' rows in turn.

    As ``strength_metrics_from_mapping`` takes them from the metrics: a value
    that is not finite is none (NaN).
    """
    for column, values in (
        (samples.vibration_strength_db, strengths.first_peak(strengths.peak_db)),
        (samples.strength_peak_amp_g, strengths.first_peak(strengths.peak_amp)),
        (samples.strength_floor_amp_g, strengths.noise_floor_amp_g),
    ):
        column[rows] = np.where(np.isfinite(values), values, nan)
    samples.set_strength_buckets(rows.tolist(), strengths.strength_buckets())


def _requested_end_us(
    *,
    timeline: RawSensorTimeline,
    samples: SampleColumns,
    rows: npt.NDArray[np.intp],
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.bool_]]:
    """When samples *rows*' raw windows end on the sensor's clock (NaN: no sample time).

    And which of them go by the sample time: those without an analysis window end.
    """
    run_start_monotonic_us = float(timeline.run_start_monotonic_us or 0)
    analysis_window_end_us = samples.analysis_window_end_us[rows]
    t_s = samples.t_s[rows]
    by_sample_time = np.isnan(analysis_window_end_us)
    timed = np.isfinite(t_s) & (t_s > 0)
    requested_end_us = np.where(
        by_sample_time,
        np.where(timed, run_start_monotonic_us + (t_s * 1_000_000.0), nan),
        run_start_monotonic_us + analysis_window_end_us,
    )
    return requested_end_us, by_sample_time
