"""Pure functions for building typed run metadata records."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from vibesensor.common.time_utils import coerce_utc_offset_seconds, utc_offset_seconds_in
from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.car import CarSnapshot
from vibesensor.dsp.vibration_strength import (
    CALIBRATION_PROFILE_ID,
    PEAK_DETECTOR_VERSION,
    STRENGTH_ALGORITHM_VERSION,
)
from vibesensor.recording.raw_capture import RawCaptureManifest
from vibesensor.recording.run_schema import (
    FFT_WINDOW_TYPE,
    PEAK_PICKER_METHOD,
    RunCarMetadata,
    RunGuidedPhase,
    RunMetadata,
    RunRawCaptureFinalize,
    RunSensorMetadata,
    RunStartClock,
)

if TYPE_CHECKING:
    from vibesensor.ingest.registry import SensorRegistry
    from vibesensor.power.monitor import PowerIssue
    from vibesensor.settings.ui_preferences import UiPreferencesService


def firmware_version_for_run(
    registry: SensorRegistry,
    run_sensors: Iterable[RunSensorMetadata] = (),
) -> str | None:
    """Collect firmware version string(s) from the run's sensors and the active ones.

    *run_sensors* are the sensors the run recorded, with the firmware each had
    then: they still count once they left the live set, as before a no-data stop.
    """
    versions: set[str] = {
        version for sensor in run_sensors if (version := (sensor.firmware_version or "").strip())
    }
    for sensor_id in registry.active_sensor_ids():
        record = registry.get(sensor_id)
        if record is None:
            continue
        firmware_version = record.firmware_version.strip()
        if firmware_version:
            versions.add(firmware_version)
    if not versions:
        return None
    if len(versions) == 1:
        return next(iter(versions))
    return ", ".join(sorted(versions))


def create_run_metadata(
    *,
    run_id: str,
    start_time_utc: str,
    sensor_model: str,
    raw_sample_rate_hz: int | None,
    feature_interval_s: float | None,
    fft_window_size_samples: int | None,
    accel_scale_g_per_lsb: float | None,
    firmware_version: str | None = None,
    vehicle_baseline_profile_id: str | None = None,
    end_time_utc: str | None = None,
    incomplete_for_order_analysis: bool = False,
    configured_raw_sample_rate_hz: int | None = None,
    recorded_utc_offset_seconds: int | None = None,
    sensor_snapshots: tuple[RunSensorMetadata, ...] = (),
    raw_capture_finalize: RunRawCaptureFinalize | None = None,
) -> RunMetadata:
    """The metadata of a newly recorded run, with the current analysis versions."""
    return RunMetadata(
        run_id=run_id,
        start_time_utc=start_time_utc,
        end_time_utc=end_time_utc,
        sensor_model=sensor_model,
        firmware_version=firmware_version,
        strength_algorithm_version=STRENGTH_ALGORITHM_VERSION,
        peak_detector_version=PEAK_DETECTOR_VERSION,
        calibration_profile_id=CALIBRATION_PROFILE_ID,
        vehicle_baseline_profile_id=vehicle_baseline_profile_id,
        raw_sample_rate_hz=raw_sample_rate_hz,
        configured_raw_sample_rate_hz=configured_raw_sample_rate_hz,
        feature_interval_s=feature_interval_s,
        fft_window_size_samples=fft_window_size_samples,
        fft_window_type=FFT_WINDOW_TYPE,
        peak_picker_method=PEAK_PICKER_METHOD,
        accel_scale_g_per_lsb=accel_scale_g_per_lsb,
        incomplete_for_order_analysis=bool(incomplete_for_order_analysis),
        recorded_utc_offset_seconds=coerce_utc_offset_seconds(recorded_utc_offset_seconds),
        sensor_snapshots=tuple(sensor_snapshots),
        raw_capture_finalize=raw_capture_finalize,
    )


def build_run_metadata(
    *,
    run_id: str,
    start_time_utc: str,
    analysis_settings_snapshot: AnalysisSettingsSnapshot,
    sensor_model: str,
    firmware_version: str | None,
    default_sample_rate_hz: int,
    metrics_log_hz: int,
    fft_window_size_samples: int,
    accel_scale_g_per_lsb: float | None,
    active_car_snapshot: CarSnapshot | None = None,
    raw_capture_manifest: RawCaptureManifest | None = None,
    raw_capture_finalize: RunRawCaptureFinalize | None = None,
    ui_preferences: UiPreferencesService | None = None,
    sensor_snapshots: tuple[RunSensorMetadata, ...] = (),
    guided_phases: tuple[RunGuidedPhase, ...] = (),
    start_time_unverified: bool = False,
    start_clock: RunStartClock | None = None,
    power_issues: tuple[PowerIssue, ...] = (),
) -> RunMetadata:
    """Assemble comprehensive typed run metadata."""
    feature_interval_s = 1.0 / max(1.0, float(metrics_log_hz))
    configured_raw_sample_rate_hz = default_sample_rate_hz if default_sample_rate_hz > 0 else None
    raw_sample_rate_hz = _canonical_raw_sample_rate_hz(
        raw_capture_manifest,
        fallback_sample_rate_hz=configured_raw_sample_rate_hz,
    )
    run_car_metadata = _run_car_metadata_for_run(
        active_car_snapshot=active_car_snapshot,
        firmware_version=firmware_version,
    )
    metadata = create_run_metadata(
        run_id=run_id,
        start_time_utc=start_time_utc,
        sensor_model=sensor_model,
        firmware_version=firmware_version,
        vehicle_baseline_profile_id=active_car_snapshot.car_id if active_car_snapshot else None,
        raw_sample_rate_hz=raw_sample_rate_hz,
        configured_raw_sample_rate_hz=configured_raw_sample_rate_hz,
        feature_interval_s=feature_interval_s,
        fft_window_size_samples=(fft_window_size_samples if fft_window_size_samples > 0 else None),
        accel_scale_g_per_lsb=accel_scale_g_per_lsb,
        recorded_utc_offset_seconds=utc_offset_seconds_in(
            ui_preferences.time_zone if ui_preferences is not None else None,
            start_time_utc,
        ),
        sensor_snapshots=sensor_snapshots,
        raw_capture_finalize=raw_capture_finalize,
    )
    metadata.analysis_settings = analysis_settings_snapshot
    metadata.car = run_car_metadata
    metadata.guided_phases = guided_phases
    metadata.start_time_unverified = start_time_unverified
    metadata.start_clock = start_clock
    metadata.power_issues = power_issues
    metadata.incomplete_for_order_analysis = not order_reference_context_complete(metadata)
    if ui_preferences is not None:
        metadata.language = str(ui_preferences.language).strip().lower() or "en"
    return metadata


def _canonical_raw_sample_rate_hz(
    raw_capture_manifest: RawCaptureManifest | None,
    *,
    fallback_sample_rate_hz: int | None,
) -> int | None:
    if raw_capture_manifest is None:
        return fallback_sample_rate_hz
    observed_rates_hz = {
        sensor.sample_rate_hz
        for sensor in raw_capture_manifest.sensors
        if sensor.sample_rate_hz > 0
    }
    if len(observed_rates_hz) == 1:
        return next(iter(observed_rates_hz))
    if len(observed_rates_hz) > 1:
        return None
    return fallback_sample_rate_hz


_SIMULATOR_DEFAULT_CAR = RunCarMetadata(
    car_id="simulator-default",
    name="VibeSensor Simulator",
    car_type="sedan",
)


def _run_car_metadata_for_run(
    *,
    active_car_snapshot: CarSnapshot | None,
    firmware_version: str | None,
) -> RunCarMetadata | None:
    """Return the minimal run-car metadata to persist for a run."""

    if active_car_snapshot is not None:
        return RunCarMetadata(
            car_id=active_car_snapshot.car_id,
            name=active_car_snapshot.name,
            car_type=active_car_snapshot.car_type,
            variant=active_car_snapshot.variant,
            order_reference_status=active_car_snapshot.order_reference_status,
            fuel_type=active_car_snapshot.fuel_type,
            drive_layout=active_car_snapshot.drive_layout,
            final_drive_axle=active_car_snapshot.final_drive_axle,
            engine_profile=active_car_snapshot.engine_profile,
        )
    tokens = [token.strip().lower() for token in str(firmware_version or "").split(",")]
    if any(token.startswith("sim-") for token in tokens if token):
        return _SIMULATOR_DEFAULT_CAR
    return None


def order_reference_context_complete(metadata: RunMetadata) -> bool:
    """Return True when typed run metadata is sufficient for order references."""
    raw_sample_rate_hz = metadata.raw_sample_rate_hz
    order_reference_spec = metadata.order_reference_spec
    tire_circumference_m = metadata.tire_circumference_m
    return bool(
        raw_sample_rate_hz
        and tire_circumference_m
        and order_reference_spec is not None
        and order_reference_spec.supports_engine_reference
    )
