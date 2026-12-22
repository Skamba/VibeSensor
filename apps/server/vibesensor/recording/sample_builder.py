"""Building one tick's sample records from the live sensor metrics."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.order_reference import order_reference_spec_from_snapshot
from vibesensor.domain.strength_metrics import StrengthPeak
from vibesensor.dsp.strength_bands import bucket_for_strength
from vibesensor.recording.dominant_axis import dominant_axis
from vibesensor.recording.sample_speed_context import resolve_speed_context
from vibesensor.recording.sensor_frame import SensorFrame

if TYPE_CHECKING:
    from vibesensor.ingest.registry import SensorRecord, SensorRegistry
    from vibesensor.live.processor import SignalProcessor
    from vibesensor.speed.source_coordinator import SpeedSourceService


LIVE_SAMPLE_WINDOW_S = 2.0
_MAX_RECORDED_PEAKS = 8


class SensorPresentation(Protocol):
    """Gives a sensor's display name and location code in the run."""

    def __call__(self, record: SensorRecord, *, sample_rate_hz: int | None) -> tuple[str, str]: ...


def recent_sensor_ids(
    registry: SensorRegistry, processor: SignalProcessor, *, max_age_s: float | None
) -> list[str]:
    """The active sensors with data at most *max_age_s* old (``None``: all active ones)."""
    sensor_ids = registry.active_sensor_ids()
    if max_age_s is not None:
        sensor_ids = processor.sensors_with_recent_data(sensor_ids, max_age_s=max_age_s)
    return sorted(set(sensor_ids))


def sensor_sample_rate_hz(
    record: SensorRecord, processor: SignalProcessor, *, default_hz: int
) -> int | None:
    """The sample rate measured, else the one the sensor announced, else the default."""
    rate_hz = (
        processor.latest_sample_rate_hz(record.sensor_id) or record.sample_rate_hz or default_hz
    )
    return int(rate_hz) if rate_hz else None


def build_sample_records(
    *,
    run_id: str,
    t_s: float,
    timestamp_utc: str,
    run_start_mono_s: float,
    registry: SensorRegistry,
    processor: SignalProcessor,
    speed_provider: SpeedSourceService,
    analysis_settings_snapshot: AnalysisSettingsSnapshot,
    default_sample_rate_hz: int,
    sensor_presentation: SensorPresentation,
    live_sample_window_s: float | None = LIVE_SAMPLE_WINDOW_S,
) -> list[SensorFrame]:
    """Build one batch of typed sample records from all active sensors."""

    order_reference = order_reference_spec_from_snapshot(analysis_settings_snapshot)
    records: list[SensorFrame] = []
    for sensor_id in recent_sensor_ids(registry, processor, max_age_s=live_sample_window_s):
        record = registry.get(sensor_id)
        if record is None:
            continue
        metrics = processor.latest_metrics(sensor_id)
        if not metrics:
            continue
        window = processor.latest_analysis_time_range(sensor_id)
        window_start_us = window_end_us = window_centre_s = None
        if window is not None:
            window_start_us = round((window.start_s - run_start_mono_s) * 1_000_000.0)
            window_end_us = round((window.end_s - run_start_mono_s) * 1_000_000.0)
            window_centre_s = window.centre_s
            if window.synced and window_start_us < 0:
                # The spectrum still reaches back before the recording started: that
                # vibration is not part of this recording (nor of its raw capture).
                # Only a clock-synced window has an exact start to tell.
                continue

        accel_x_g, accel_y_g, accel_z_g = processor.latest_sample_xyz(sensor_id) or (
            None,
            None,
            None,
        )
        strength_db = peak_amp_g = floor_amp_g = None
        top_peaks: tuple[StrengthPeak, ...] = ()
        strength = metrics.get("combined", {}).get("strength_metrics")
        if strength is not None:
            strength_db = strength["vibration_strength_db"]
            peak_amp_g = strength["peak_amp_g"]
            floor_amp_g = strength["noise_floor_amp_g"]
            top_peaks = tuple(
                StrengthPeak(**peak) for peak in strength["top_peaks"][:_MAX_RECORDED_PEAKS]
            )
        dominant_hz = top_peaks[0].hz if top_peaks else None
        speed = resolve_speed_context(
            speed_provider.speed_context_at(window_centre_s), analysis_settings_snapshot
        )
        sample_rate_hz = sensor_sample_rate_hz(record, processor, default_hz=default_sample_rate_hz)
        sensor_name, location = sensor_presentation(record, sample_rate_hz=sample_rate_hz)
        records.append(
            SensorFrame(
                run_id=run_id,
                timestamp_utc=timestamp_utc,
                t_s=t_s,
                sensor_id=sensor_id,
                sensor_name=sensor_name,
                location=location,
                sample_rate_hz=sample_rate_hz,
                speed_kmh=speed.speed_kmh,
                gps_speed_kmh=speed.gps_speed_kmh,
                speed_source=speed.speed_source,
                engine_rpm=speed.engine_rpm,
                engine_rpm_source=speed.engine_rpm_source,
                # Unknown ratios are 0.0 in the settings; samples record them as missing.
                gear=(order_reference and order_reference.current_gear_ratio) or None,
                final_drive_ratio=(order_reference and order_reference.final_drive_ratio) or None,
                accel_x_g=accel_x_g,
                accel_y_g=accel_y_g,
                accel_z_g=accel_z_g,
                dominant_freq_hz=dominant_hz,
                dominant_axis=dominant_axis(metrics, dominant_hz),
                top_peaks=top_peaks,
                vibration_strength_db=strength_db,
                strength_bucket=None if strength_db is None else bucket_for_strength(strength_db),
                strength_peak_amp_g=peak_amp_g,
                strength_floor_amp_g=floor_amp_g,
                frames_dropped_total=record.frames_dropped,
                # Expected drops (queued while the server restarted, a Bluetooth
                # scan) are not run loss; frames lost in the run show as dropped.
                queue_overflow_drops=(
                    record.queue_overflow_drops - record.expected_queue_overflow_drops
                ),
                analysis_window_start_us=window_start_us,
                analysis_window_end_us=window_end_us,
                analysis_window_synced=None if window is None else window.synced,
            )
        )
    return records
