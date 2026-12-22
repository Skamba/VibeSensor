"""Pure functions for building typed run metadata records."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from vibesensor.common.time_utils import utc_offset_seconds_in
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
    ui_preferences: UiPreferencesService,
    active_car_snapshot: CarSnapshot | None = None,
    raw_capture_manifest: RawCaptureManifest | None = None,
    raw_capture_finalize: RunRawCaptureFinalize | None = None,
    sensor_snapshots: tuple[RunSensorMetadata, ...] = (),
    guided_phases: tuple[RunGuidedPhase, ...] = (),
    start_time_unverified: bool = False,
    start_clock: RunStartClock | None = None,
    power_issues: tuple[PowerIssue, ...] = (),
) -> RunMetadata:
    """The metadata of a run recorded now, with the current analysis versions."""
    metadata = RunMetadata(
        run_id=run_id,
        start_time_utc=start_time_utc,
        end_time_utc=None,
        sensor_model=sensor_model,
        firmware_version=firmware_version,
        strength_algorithm_version=STRENGTH_ALGORITHM_VERSION,
        peak_detector_version=PEAK_DETECTOR_VERSION,
        calibration_profile_id=CALIBRATION_PROFILE_ID,
        vehicle_baseline_profile_id=active_car_snapshot.car_id if active_car_snapshot else None,
        raw_sample_rate_hz=_observed_sample_rate_hz(
            raw_capture_manifest, default_hz=default_sample_rate_hz
        ),
        configured_raw_sample_rate_hz=default_sample_rate_hz,
        feature_interval_s=1.0 / metrics_log_hz,
        fft_window_size_samples=fft_window_size_samples,
        fft_window_type=FFT_WINDOW_TYPE,
        peak_picker_method=PEAK_PICKER_METHOD,
        accel_scale_g_per_lsb=accel_scale_g_per_lsb,
        analysis_settings=analysis_settings_snapshot,
        car=_run_car_metadata_for_run(
            active_car_snapshot=active_car_snapshot, firmware_version=firmware_version
        ),
        sensor_snapshots=sensor_snapshots,
        raw_capture_finalize=raw_capture_finalize,
        language=ui_preferences.language,
        recorded_utc_offset_seconds=utc_offset_seconds_in(ui_preferences.time_zone, start_time_utc),
        guided_phases=guided_phases,
        start_time_unverified=start_time_unverified,
        start_clock=start_clock,
        power_issues=power_issues,
    )
    metadata.incomplete_for_order_analysis = not metadata.reference_complete
    return metadata


def _observed_sample_rate_hz(manifest: RawCaptureManifest | None, *, default_hz: int) -> int | None:
    """The one rate the run's sensors sent at, or ``None`` when they differ."""
    # A rate of 0 is one the capture could not establish.
    sensors = manifest.sensors if manifest else ()
    rates_hz = {sensor.sample_rate_hz for sensor in sensors if sensor.sample_rate_hz}
    if not rates_hz:
        return default_hz
    return rates_hz.pop() if len(rates_hz) == 1 else None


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
