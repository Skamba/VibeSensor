"""Finds a sample's analysis window in a sensor's raw capture, by the chunks' timestamps."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
import numpy.typing as npt

from vibesensor.recording.raw_capture import (
    RawCaptureChunkTable,
    RawCaptureSensorClockSync,
    RawCaptureSensorData,
)

type FloatArray = npt.NDArray[np.float64]
type IntArray = npt.NDArray[np.int64]
type RawTimelineCoverageState = Literal["complete", "partial", "missing"]

_TIMING_TOLERANCE_SAMPLES = 0.75

__all__ = [
    "RawSensorTimeline",
    "RawTimelineChunks",
    "RawTimelineIntervals",
    "RawTimelineWindow",
    "RawWindowSegment",
    "assemble_raw_window_samples",
    "build_raw_sensor_timeline",
    "contiguous_raw_window_starts",
    "resolve_raw_window_end_time",
]


@dataclass(frozen=True, slots=True, eq=False)
class RawTimelineIntervals:
    """Gap or overlap intervals in chunk order: starts never decrease.

    ``end_reach_us`` is the running maximum of the interval ends, so whether any
    interval overlaps a window is one binary search instead of a scan.
    """

    start_us: FloatArray
    end_us: FloatArray
    end_reach_us: FloatArray

    def __len__(self) -> int:
        return int(self.start_us.shape[0])

    def intersects(self, *, start_us: float, end_us: float, tolerance_us: float) -> bool:
        """Whether any interval starts before ``end - tol`` and ends after ``start + tol``."""
        before_end = int(np.searchsorted(self.start_us, end_us - tolerance_us, side="left"))
        return before_end > 0 and bool(self.end_reach_us[before_end - 1] > start_us + tolerance_us)

    def intersect_each(
        self, *, start_us: FloatArray, end_us: FloatArray, tolerance_us: float
    ) -> npt.NDArray[np.bool_]:
        """``intersects`` of each ``(start_us[i], end_us[i])``, all at once."""
        if len(self) == 0:
            return np.zeros(end_us.shape, dtype=np.bool_)
        before_end = np.searchsorted(self.start_us, end_us - tolerance_us, side="left")
        reach = self.end_reach_us[np.maximum(before_end - 1, 0)]
        return (before_end > 0) & (reach > start_us + tolerance_us)


@dataclass(frozen=True, slots=True, eq=False)
class RawTimelineChunks:
    """Chronological chunk timing plus append-order raw-buffer offsets, as columns.

    ``end_reach_us`` (running maximum of ``end_us + tolerance``) and
    ``start_floor_us`` (``start_us - tolerance``) never decrease, so locating the
    chunk a window ends in is a binary search.
    """

    sample_start: IntArray
    sample_end: IntArray
    start_us: FloatArray
    end_us: FloatArray
    end_reach_us: FloatArray
    start_floor_us: FloatArray

    def __len__(self) -> int:
        return int(self.start_us.shape[0])

    def window_end_chunk_index(self, requested_end_us: float) -> int | None:
        """The first chunk (in time order) the window end falls in, within tolerance.

        ``None`` when the end lies before that chunk's start, past every chunk, or
        before the first chunk.
        """
        first_reaching = int(np.searchsorted(self.end_reach_us, requested_end_us, side="left"))
        first_after = int(np.searchsorted(self.start_floor_us, requested_end_us, side="right"))
        if first_reaching >= len(self) or first_after <= first_reaching:
            return None
        return first_reaching


@dataclass(frozen=True, slots=True)
class RawSensorTimeline:
    """When one sensor's raw samples were taken, and where that timing breaks off."""

    sample_period_us: float
    timing_tolerance_us: float
    chunks: RawTimelineChunks
    gap_intervals: RawTimelineIntervals
    overlap_intervals: RawTimelineIntervals
    run_start_monotonic_us: int | None
    clock_sync: RawCaptureSensorClockSync | None

    @property
    def legacy(self) -> bool:
        """Recorded before captures stored what places a sensor's chunks on the run's clock."""
        return self.run_start_monotonic_us is None or self.clock_sync is None

    @property
    def sync_unverified(self) -> bool:
        return (
            self.run_start_monotonic_us is not None
            and self.clock_sync is not None
            and not self.clock_sync.verified
        )

    @property
    def anchored(self) -> bool:
        """Whether run times say where in the raw samples a window lies."""
        return len(self.chunks) > 0 and not self.legacy and not self.sync_unverified


@dataclass(frozen=True, slots=True)
class RawWindowSegment:
    sample_start: int
    sample_end: int


@dataclass(frozen=True, slots=True)
class RawTimelineWindow:
    coverage_state: RawTimelineCoverageState
    # The window's samples in the raw buffer, in time order; only of a complete window.
    segments: tuple[RawWindowSegment, ...] = ()


_MISSING = RawTimelineWindow("missing")
_PARTIAL = RawTimelineWindow("partial")


def build_raw_sensor_timeline(
    sensor_data: RawCaptureSensorData, *, run_start_monotonic_us: int | None
) -> RawSensorTimeline:
    sample_rate_hz = sensor_data.manifest.sample_rate_hz
    sample_period_us = 1_000_000.0 / float(sample_rate_hz) if sample_rate_hz > 0 else 0.0
    tolerance_us = max(1.0, sample_period_us * _TIMING_TOLERANCE_SAMPLES)
    chunks = _timeline_chunks(
        sensor_data.chunks, sample_period_us=sample_period_us, tolerance_us=tolerance_us
    )
    previous_end_us = chunks.end_us[:-1]
    current_start_us = chunks.start_us[1:]
    delta_us = current_start_us - previous_end_us
    gaps = delta_us > tolerance_us
    overlaps = delta_us < -tolerance_us
    return RawSensorTimeline(
        sample_period_us=sample_period_us,
        timing_tolerance_us=tolerance_us,
        chunks=chunks,
        gap_intervals=_intervals(previous_end_us[gaps], current_start_us[gaps]),
        overlap_intervals=_intervals(
            current_start_us[overlaps],
            np.minimum(previous_end_us[overlaps], chunks.end_us[1:][overlaps]),
        ),
        run_start_monotonic_us=run_start_monotonic_us,
        clock_sync=sensor_data.manifest.clock_sync,
    )


def _timeline_chunks(
    table: RawCaptureChunkTable, *, sample_period_us: float, tolerance_us: float
) -> RawTimelineChunks:
    # Chronological; ties keep append order. Empty chunks carry no samples.
    order = np.lexsort((table.sample_start, table.t0_us))
    order = order[table.sample_count[order] > 0]
    sample_start = table.sample_start[order]
    sample_count = table.sample_count[order]
    start_us = table.t0_us[order].astype(np.float64)
    end_us = start_us + (sample_count.astype(np.float64) * sample_period_us)
    return RawTimelineChunks(
        sample_start=sample_start,
        sample_end=sample_start + sample_count,
        start_us=start_us,
        end_us=end_us,
        end_reach_us=np.maximum.accumulate(end_us + tolerance_us),
        start_floor_us=start_us - tolerance_us,
    )


def _intervals(start_us: FloatArray, end_us: FloatArray) -> RawTimelineIntervals:
    return RawTimelineIntervals(
        start_us=start_us, end_us=end_us, end_reach_us=np.maximum.accumulate(end_us)
    )


def resolve_raw_window_end_time(
    *,
    timeline: RawSensorTimeline,
    requested_end_us: float,
    sample_count: int,
) -> RawTimelineWindow:
    """The *sample_count* samples up to *requested_end_us*: missing where the capture does not
    reach, partial where a gap or overlap breaks it."""
    if not timeline.anchored or timeline.sample_period_us <= 0:
        return _MISSING
    chunks = timeline.chunks
    tolerance_us = timeline.timing_tolerance_us
    requested_start_us = requested_end_us - (float(sample_count) * timeline.sample_period_us)
    if requested_start_us < 0:
        return _MISSING
    if any(
        intervals.intersects(
            start_us=requested_start_us, end_us=requested_end_us, tolerance_us=tolerance_us
        )
        for intervals in (timeline.gap_intervals, timeline.overlap_intervals)
    ):
        return _PARTIAL
    if (
        requested_start_us < float(chunks.start_us[0]) - tolerance_us
        or requested_end_us > float(chunks.end_us[-1]) + tolerance_us
    ):
        return _MISSING
    segments = _window_segments(
        timeline=timeline, requested_end_us=requested_end_us, sample_count=sample_count
    )
    return RawTimelineWindow("complete", segments) if segments else _MISSING


def contiguous_raw_window_starts(
    *,
    timeline: RawSensorTimeline,
    requested_end_us: FloatArray,
    sample_count: int,
) -> IntArray:
    """Where each window ``resolve_raw_window_end_time`` finds complete starts in the raw samples.

    All windows at once, at a fraction of the cost of one call each. The raw
    sample index each window starts at, where the window is complete and its
    segments follow on in the raw buffer (one slice: the chunks were stored in
    time order); -1 for the rest, which ``resolve_raw_window_end_time`` finds
    incomplete or splits into segments.
    """
    starts = np.full(requested_end_us.shape, -1, dtype=np.int64)
    chunks = timeline.chunks
    period_us = timeline.sample_period_us
    if not timeline.anchored or period_us <= 0 or sample_count <= 0:
        return starts
    # The checks of ``resolve_raw_window_end_time``, in its floating-point steps.
    tolerance_us = timeline.timing_tolerance_us
    end_us = requested_end_us
    start_us = end_us - (float(sample_count) * period_us)
    end_chunk = np.searchsorted(chunks.end_reach_us, end_us, side="left")
    complete = (
        (start_us >= 0)
        & ~timeline.gap_intervals.intersect_each(
            start_us=start_us, end_us=end_us, tolerance_us=tolerance_us
        )
        & ~timeline.overlap_intervals.intersect_each(
            start_us=start_us, end_us=end_us, tolerance_us=tolerance_us
        )
        & (start_us >= float(chunks.start_us[0]) - tolerance_us)
        & (end_us <= float(chunks.end_us[-1]) + tolerance_us)
        & (end_chunk < len(chunks))
        & (np.searchsorted(chunks.start_floor_us, end_us, side="right") > end_chunk)
    )
    end_chunk = np.where(complete, end_chunk, 0)
    # ``_window_segments``: the window ends ``relative`` samples into its end chunk
    # (within the chunk) and takes the ``sample_count`` samples before that, in
    # time order across chunks.
    relative = np.where(complete, (end_us - chunks.start_us[end_chunk]) / period_us, 0.0)
    lengths = chunks.sample_end - chunks.sample_start
    chunk_end = np.cumsum(lengths)
    chunk_offset = chunk_end - lengths
    window_end = chunk_offset[end_chunk] + np.minimum(
        np.maximum(np.rint(relative), 0.0).astype(np.int64), lengths[end_chunk]
    )
    window_start = window_end - sample_count
    complete &= window_start >= 0
    window_start = np.where(complete, window_start, 0)
    first_chunk = np.searchsorted(chunk_end, window_start, side="right")
    last_chunk = np.searchsorted(chunk_end, window_end - 1, side="right")
    # Chunks before which the raw buffer jumps, counted: none within a window
    # means one slice.
    jumps = np.concatenate(([0], np.cumsum(chunks.sample_start[1:] != chunks.sample_end[:-1])))
    first_chunk = np.minimum(first_chunk, len(chunks) - 1)
    last_chunk = np.minimum(last_chunk, len(chunks) - 1)
    complete &= jumps[last_chunk] == jumps[first_chunk]
    raw_start = chunks.sample_start[first_chunk] + (window_start - chunk_offset[first_chunk])
    starts[complete] = raw_start[complete]
    return starts


def assemble_raw_window_samples(
    *,
    sensor_data: RawCaptureSensorData,
    segments: tuple[RawWindowSegment, ...],
) -> np.ndarray:
    return np.vstack(
        [sensor_data.samples_i16[segment.sample_start : segment.sample_end] for segment in segments]
    )


def _window_segments(
    *,
    timeline: RawSensorTimeline,
    requested_end_us: float,
    sample_count: int,
) -> tuple[RawWindowSegment, ...]:
    """The window's samples, chunk by chunk back from its end; none if they do not reach."""
    chunks = timeline.chunks
    end_chunk = chunks.window_end_chunk_index(requested_end_us)
    if end_chunk is None:
        return ()
    into_end_chunk_us = requested_end_us - float(chunks.start_us[end_chunk])
    end_offset = max(0, round(into_end_chunk_us / timeline.sample_period_us))
    segments: list[RawWindowSegment] = []
    remaining = sample_count
    for index in range(end_chunk, -1, -1):
        chunk_start, raw_end = int(chunks.sample_start[index]), int(chunks.sample_end[index])
        if index == end_chunk:
            raw_end = min(raw_end, chunk_start + end_offset)
        raw_start = max(chunk_start, raw_end - remaining)
        if raw_end > raw_start:
            segments.append(RawWindowSegment(sample_start=raw_start, sample_end=raw_end))
            remaining -= raw_end - raw_start
        if remaining == 0:
            return tuple(reversed(segments))
    return ()
