from __future__ import annotations

from dataclasses import dataclass

from vibesensor.dsp.fft_analysis import FloatArray, SpectrumByAxis
from vibesensor.dsp.vibration_strength import VibrationStrengthMetrics
from vibesensor.live.analysis_time_range import AnalysisTimeRange
from vibesensor.live.payload_types import SensorMetrics

__all__ = ["MetricsComputationResult", "MetricsSnapshot", "ProcessorConfig", "ProcessorStats"]


@dataclass(frozen=True, slots=True)
class ProcessorConfig:
    """Immutable live-processing configuration."""

    sample_rate_hz: int
    waveform_seconds: int
    waveform_display_hz: int
    fft_n: int
    spectrum_min_hz: float
    spectrum_max_hz: float
    accel_scale_g_per_lsb: float | None

    def buffer_capacity(self, sample_rate_hz: int) -> int:
        """Samples a sensor's buffer holds: ``waveform_seconds`` of them, never
        fewer than one FFT block, or a low-rate sensor never gets a spectrum."""
        return max(sample_rate_hz * self.waveform_seconds, self.fft_n)


@dataclass(slots=True)
class ProcessorStats:
    """Mutable observability counters owned by the signal processor."""

    total_ingested_samples: int = 0
    buffer_overflow_drops: int = 0
    total_compute_calls: int = 0
    last_compute_duration_s: float = 0.0
    last_compute_all_duration_s: float = 0.0
    last_ingest_duration_s: float = 0.0


@dataclass(frozen=True, slots=True)
class MetricsSnapshot:
    """Immutable compute input copied from shared buffer state."""

    sensor_id: str
    sample_rate_hz: int
    ingest_generation: int
    fft_block: FloatArray | None
    analysis_time_range: AnalysisTimeRange | None = None
    buffer_epoch: int = 0
    reset_generation: int = 0


@dataclass(frozen=True, slots=True)
class MetricsComputationResult:
    """Computed metrics/spectrum ready to commit back into shared state."""

    sensor_id: str
    sample_rate_hz: int
    ingest_generation: int
    metrics: SensorMetrics
    spectrum_by_axis: SpectrumByAxis
    strength_metrics: VibrationStrengthMetrics
    has_fft_data: bool
    duration_s: float
    analysis_time_range: AnalysisTimeRange | None = None
    buffer_epoch: int = 0
    reset_generation: int = 0
