"""What the live processor hands between its sensor buffers and the FFT."""

from __future__ import annotations

from dataclasses import dataclass

from vibesensor.dsp.fft_analysis import BlockSpectrum, FloatArray

__all__ = ["AnalysisTimeRange", "ComputedMetrics", "MetricsSnapshot"]


@dataclass(frozen=True, slots=True)
class AnalysisTimeRange:
    """The time an FFT block spans, on the server's monotonic clock.

    ``synced`` is whether it comes from the sensor's own (synced) timestamps
    rather than from when its frames arrived. ``centre_s`` is the time the
    block's spectrum describes: its middle, or where the samples present weigh
    in when frames were lost.
    """

    start_s: float
    end_s: float
    synced: bool
    centre_s: float


@dataclass(frozen=True, slots=True, eq=False)
class MetricsSnapshot:
    """A sensor's newest FFT block, copied from its buffer, and which state of it that was."""

    sensor_id: str
    sample_rate_hz: int
    fft_block: FloatArray | None
    """``None`` while the buffer holds less than one block."""
    time_range: AnalysisTimeRange
    ingest_generation: int
    buffer_epoch: int
    reset_generation: int


@dataclass(frozen=True, slots=True, eq=False)
class ComputedMetrics:
    """What was computed from a snapshot: its spectrum and the time that describes."""

    snapshot: MetricsSnapshot
    spectrum: BlockSpectrum | None
    """``None`` without a full block, or when too much of it was lost."""
    time_range: AnalysisTimeRange
    duration_s: float
