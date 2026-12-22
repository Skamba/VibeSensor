"""Sample-building and flush coordination extracted from ``RunRecorder``."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from vibesensor.common.time_utils import utc_now_iso
from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.recording.lifecycle_state import (
    ActiveRunSnapshot,
    AutoStopReason,
    RunLifecycleState,
)
from vibesensor.recording.persistence_writer import RunPersistenceWriter
from vibesensor.recording.sample_builder import (
    LIVE_SAMPLE_WINDOW_S,
    SensorPresentation,
    build_sample_records,
    recent_sensor_ids,
    sensor_sample_rate_hz,
)
from vibesensor.recording.sensor_frame import SensorFrame

if TYPE_CHECKING:
    from vibesensor.ingest.registry import SensorRegistry
    from vibesensor.live.processor import SignalProcessor
    from vibesensor.speed.source_coordinator import SpeedSourceService

AnalysisSettingsProvider = Callable[[], AnalysisSettingsSnapshot]
CurrentTotalProvider = Callable[[], int]
RunIdProvider = Callable[[], str | None]
MonotonicFn = Callable[[], float]
TimestampFn = Callable[[], str]

__all__ = ["SampleFlushOrchestrator"]


class SampleFlushOrchestrator:
    """Own sample building, flush decisions, and auto-stop timing checks."""

    def __init__(
        self,
        *,
        registry: SensorRegistry,
        gps_monitor: SpeedSourceService,
        processor: SignalProcessor,
        analysis_settings_snapshot: AnalysisSettingsProvider,
        default_sample_rate_hz: int,
        sensor_presentation: SensorPresentation,
        lifecycle: RunLifecycleState,
        persistence: RunPersistenceWriter,
        active_frames_total: CurrentTotalProvider,
        current_run_id: RunIdProvider,
        monotonic: MonotonicFn = time.monotonic,
        timestamp_utc: TimestampFn = utc_now_iso,
    ) -> None:
        self._registry = registry
        self._gps_monitor = gps_monitor
        self._processor = processor
        self._analysis_settings_snapshot = analysis_settings_snapshot
        self._default_sample_rate_hz = default_sample_rate_hz
        self._sensor_presentation = sensor_presentation
        self._lifecycle = lifecycle
        self._persistence = persistence
        self._active_frames_total = active_frames_total
        self._current_run_id = current_run_id
        self._monotonic = monotonic
        self._timestamp_utc = timestamp_utc

    def _refresh_recent_sensor_metrics(
        self,
        *,
        max_age_s: float | None = LIVE_SAMPLE_WINDOW_S,
    ) -> None:
        """Refresh metrics only for sensors that still have recent live samples."""
        for sensor_id in recent_sensor_ids(self._registry, self._processor, max_age_s=max_age_s):
            record = self._registry.get(sensor_id)
            if record is not None:
                self._processor.compute_metrics(
                    sensor_id,
                    sample_rate_hz=sensor_sample_rate_hz(
                        record, self._processor, default_hz=self._default_sample_rate_hz
                    ),
                )

    def build_sample_records(
        self,
        *,
        run_id: str,
        t_s: float,
        timestamp_utc: str,
        live_sample_window_s: float | None = LIVE_SAMPLE_WINDOW_S,
        run_start_mono_s: float,
    ) -> list[SensorFrame]:
        return build_sample_records(
            run_id=run_id,
            t_s=t_s,
            timestamp_utc=timestamp_utc,
            registry=self._registry,
            processor=self._processor,
            speed_provider=self._gps_monitor,
            analysis_settings_snapshot=self._analysis_settings_snapshot(),
            default_sample_rate_hz=self._default_sample_rate_hz,
            sensor_presentation=self._sensor_presentation,
            live_sample_window_s=live_sample_window_s,
            run_start_mono_s=run_start_mono_s,
        )

    def pending_flush_snapshot(self) -> ActiveRunSnapshot | None:
        return self._lifecycle.pending_flush_snapshot(
            current_total=self._active_frames_total(),
            history_run_created=self._persistence.history_run_created,
        )

    def append_records(
        self,
        run_id: str,
        start_time_utc: str,
        run_start_mono_s: float,
        *,
        prebuilt_rows: list[SensorFrame] | None = None,
        refresh_metrics: bool = False,
    ) -> AutoStopReason | None:
        """Append one tick of rows; return why the run should auto-stop, if it should."""
        now_mono_s = self._monotonic()
        if self._current_run_id() != run_id:
            return None

        if prebuilt_rows is None and refresh_metrics:
            # Capture one final up-to-date metrics snapshot before stop/rollover
            # finalizes the run; short runs can otherwise miss their first
            # FFT-complete batch depending on processing-loop timing.
            self._refresh_recent_sensor_metrics()

        current_total = self._active_frames_total()
        self._lifecycle.refresh_data_progress(
            now_mono_s=now_mono_s,
            current_total=current_total,
        )
        history_created = self._persistence.history_run_created
        t_s = max(0.0, now_mono_s - run_start_mono_s)
        current_timestamp = self._timestamp_utc()

        if prebuilt_rows is not None:
            rows = [replace(row, t_s=t_s, timestamp_utc=current_timestamp) for row in prebuilt_rows]
        else:
            rows = self.build_sample_records(
                run_id=run_id,
                t_s=t_s,
                timestamp_utc=current_timestamp,
                run_start_mono_s=run_start_mono_s,
            )
            if refresh_metrics and (
                not rows or not any(row.vibration_strength_db is not None for row in rows)
            ):
                # CI-short runs can land just beyond the normal recent-data window
                # after the simulator stops; salvage one final FFT-complete batch.
                self._refresh_recent_sensor_metrics(max_age_s=None)
                rows = self.build_sample_records(
                    run_id=run_id,
                    t_s=t_s,
                    timestamp_utc=current_timestamp,
                    live_sample_window_s=None,
                    run_start_mono_s=run_start_mono_s,
                )

        if (
            prebuilt_rows is not None
            and rows
            and self._lifecycle.should_drop_prebuilt_rows(
                current_total=current_total,
                history_run_created=history_created,
            )
        ):
            rows = []

        if rows:
            if self._current_run_id() != run_id:
                return None
            self._lifecycle.mark_rows_written(now_mono_s=now_mono_s)
            self._persistence.append_rows(
                run_id=run_id,
                start_time_utc=start_time_utc,
                rows=rows,
            )

        if self._current_run_id() != run_id:
            return None
        return self._lifecycle.auto_stop_reason(now_mono_s=now_mono_s)
