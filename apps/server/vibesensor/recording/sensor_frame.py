"""Canonical typed sample record shared across recording and persistence."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from vibesensor.domain.strength_metrics import StrengthPeak

if TYPE_CHECKING:
    from vibesensor.dsp.window_spectrum import WindowSpectrum

__all__ = ["SensorFrame", "SensorFrameDecodeError"]


class SensorFrameDecodeError(ValueError):
    """A stored sample row holds a value its field cannot have."""


@dataclass(slots=True)
class SensorFrame:
    """A single sample record shared by run recording and persistence.

    ``top_peaks`` stays typed as :class:`StrengthPeak` objects internally and
    is serialized back to JSON payload dicts only at explicit boundaries. The
    post-stop analysis loads frames without them and reads a run's peaks as
    columns (``SamplePeaks``). ``spectrum`` is the window's combined spectrum
    when the post-stop analysis rebuilt it from the raw capture; it lives in
    memory only and is never stored or exported.
    """

    run_id: str
    timestamp_utc: str
    t_s: float | None
    sensor_id: str
    sensor_name: str
    location: str
    sample_rate_hz: int | None
    speed_kmh: float | None
    gps_speed_kmh: float | None
    speed_source: str
    engine_rpm: float | None
    engine_rpm_source: str
    gear: float | None
    final_drive_ratio: float | None
    accel_x_g: float | None
    accel_y_g: float | None
    accel_z_g: float | None
    dominant_freq_hz: float | None
    dominant_axis: str
    top_peaks: tuple[StrengthPeak, ...]
    vibration_strength_db: float | None
    strength_bucket: str | None
    strength_peak_amp_g: float | None
    strength_floor_amp_g: float | None
    frames_dropped_total: int
    queue_overflow_drops: int
    analysis_window_start_us: int | None = None
    analysis_window_end_us: int | None = None
    analysis_window_synced: bool | None = None
    spectrum: WindowSpectrum | None = field(default=None, repr=False, compare=False)
