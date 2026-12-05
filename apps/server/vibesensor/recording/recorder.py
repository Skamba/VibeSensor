"""Thin recording orchestrator around the focused run helpers."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from threading import RLock
from typing import TYPE_CHECKING

from vibesensor.analysis.post_analysis import PostAnalysisWorker
from vibesensor.analysis.post_analysis_summary import build_post_analysis_summary
from vibesensor.common.structured_logging import log_extra
from vibesensor.common.time_utils import utc_now_iso
from vibesensor.common.type_checks import NUMERIC_TYPES
from vibesensor.domain.analysis_settings import (
    ANALYSIS_SETTINGS_DEFAULTS,
    AnalysisSettingsSnapshot,
)
from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
from vibesensor.recording.capture_readiness_evaluator import CaptureReadinessTracker
from vibesensor.recording.capture_readiness_observation import observe_capture_readiness
from vibesensor.recording.finalize_stages import ActiveRunFinalizeResult, finalize_active_run
from vibesensor.recording.lifecycle_state import (
    MAX_RECORDING_DURATION_S,
    AutoStopReason,
    RecordingStopReason,
    RunLifecycleState,
)
from vibesensor.recording.persistence_writer import RunPersistenceWriter
from vibesensor.recording.raw_capture import RawCaptureClockProofState, RawCaptureSensorClockSync
from vibesensor.recording.raw_capture_finalize_registry import RawCaptureFinalizeRegistry
from vibesensor.recording.raw_capture_writer import RawCaptureFinalizeResult, RunRawCaptureWriter
from vibesensor.recording.recording_session import RunRecordingSessionService
from vibesensor.recording.run_metadata_builder import build_run_metadata, firmware_version_for_run
from vibesensor.recording.run_schema import GuidedPhaseName, RunMetadata
from vibesensor.recording.sample_flush import SampleFlushOrchestrator
from vibesensor.recording.status_reporting import (
    RunRecorderStatusSnapshot,
    build_run_recorder_health_snapshot,
)
from vibesensor.settings.analysis_settings_codec import analysis_settings_snapshot_from_mapping

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB
    from vibesensor.ingest.registry import SensorRegistry
    from vibesensor.live.processor import SignalProcessor
    from vibesensor.power.monitor import PowerIssue
    from vibesensor.recording.status_reporting import RunRecorderHealthSnapshot
    from vibesensor.settings.car_settings import CarSettingsService
    from vibesensor.settings.sensor_settings import SensorSettingsService
    from vibesensor.settings.ui_preferences import UiPreferencesService
    from vibesensor.speed.source_coordinator import SpeedSourceService

LOGGER = logging.getLogger(__name__)
_RAW_CAPTURE_MAX_SYNC_AGE_US = 15_000_000
_RAW_CAPTURE_MAX_SYNC_RTT_US = 50_000
_DB_THREAD_TIMEOUT_S = 10.0
_DB_TIMEOUT_ERROR = "metrics logger DB call timed out"

__all__ = ["RecorderShutdownReport", "RunRecorder", "RunRecorderConfig"]


@dataclass(kw_only=True)
class RunRecorderConfig:
    """Static configuration bundle for :class:`RunRecorder`."""

    sensor_model: str
    default_sample_rate_hz: int
    fft_window_size_samples: int
    metrics_log_hz: int = 4
    accel_scale_g_per_lsb: float | None = None
    persist_history_db: bool = True
    no_data_timeout_s: float = 60.0
    """Sensor silence that stops a run. A sensor's Wi-Fi reconnect (15 s connect
    timeout, then retries at most 10 s apart) can take 25 s or more, and the raw
    capture records the gap, so a run waits a minute before giving up."""
    max_recording_duration_s: float = MAX_RECORDING_DURATION_S


@dataclass(frozen=True, slots=True)
class RecorderShutdownReport:
    completed: bool
    active_run_id_before_stop: str | None
    analysis_queue_depth: int
    analysis_active_run_id: str | None
    analysis_queue_oldest_age_s: float | None
    analysis_in_progress: bool
    write_error: str | None
    final_status: RunRecorderStatusSnapshot


class RunRecorder:
    """Manages recording of runs, post-analysis, and history persistence."""

    def __init__(
        self,
        config: RunRecorderConfig,
        registry: SensorRegistry,
        gps_monitor: SpeedSourceService,
        processor: SignalProcessor,
        history_db: HistoryDB | None = None,
        settings_reader: CarSettingsService | None = None,
        sensor_metadata_reader: SensorSettingsService | None = None,
        ui_preferences: UiPreferencesService | None = None,
        ingest_diagnostics: IngestDiagnosticsCollector | None = None,
        clock_trusted: Callable[[], bool] | None = None,
        after_analysis: Callable[[], object] | None = None,
        power_issues_since: Callable[[float], tuple[PowerIssue, ...]] | None = None,
    ):
        self.metrics_log_hz = max(1, config.metrics_log_hz)
        self.registry = registry
        self.gps_monitor = gps_monitor
        self.processor = processor
        self._settings_reader = settings_reader
        self._sensor_metadata_reader = sensor_metadata_reader
        self.sensor_model = config.sensor_model.strip() or "unknown"
        self.default_sample_rate_hz = int(config.default_sample_rate_hz)
        self.fft_window_size_samples = int(config.fft_window_size_samples)
        scale = config.accel_scale_g_per_lsb
        self.accel_scale_g_per_lsb = (
            float(scale) if isinstance(scale, NUMERIC_TYPES) and scale > 0 else None
        )
        self._lock = RLock()
        self._history_db = history_db
        self._ui_preferences = ui_preferences
        self._capture_readiness = CaptureReadinessTracker()

        self._lifecycle = RunLifecycleState(
            no_data_timeout_s=max(1.0, float(config.no_data_timeout_s)),
            max_duration_s=max(1.0, float(config.max_recording_duration_s)),
        )

        self._persistence = RunPersistenceWriter(
            lock=self._lock,
            history_db=history_db,
            persist_history_db_enabled=config.persist_history_db,
            run_id_matches=self._run_id_matches,
            metadata_builder=self._run_metadata,
            monotonic=lambda: time.monotonic(),
            sleep=lambda seconds: time.sleep(seconds),
            logger_provider=lambda: LOGGER,
        )

        self.post_analysis = PostAnalysisWorker(
            history_db=history_db,
            error_callback=self._persistence.set_last_write_error,
            clear_error_callback=self._persistence.clear_last_write_error,
            analysis_runner=build_post_analysis_summary,
            after_run=after_analysis,
        )
        # A write-disabled DB (failed quick_check at open) stores no run, so a raw
        # capture written beside it could never be found again: record none there.
        raw_capture_db = (
            history_db
            if history_db is not None
            and config.persist_history_db
            and not history_db.corruption_detected
            else None
        )
        self.raw_capture = RunRawCaptureWriter(
            history_db=raw_capture_db,
            logger=LOGGER,
            ingest_diagnostics=ingest_diagnostics,
            sensor_sync_snapshotter=lambda sensor_ids: _snapshot_raw_capture_sensor_sync(
                self.registry,
                sensor_ids,
            ),
            late_finalize_callback=self._handle_late_raw_capture_finalize_result,
        )
        self._raw_capture_finalize_registry = RawCaptureFinalizeRegistry(logger=LOGGER)
        self._recording_session = RunRecordingSessionService(
            lock=self._lock,
            registry=self.registry,
            processor=self.processor,
            settings_reader=settings_reader,
            sensor_metadata_reader=sensor_metadata_reader,
            lifecycle=self._lifecycle,
            persistence=self._persistence,
            raw_capture=self.raw_capture,
            analysis_settings_snapshot=self._analysis_settings_snapshot,
            active_frames_total=lambda: _active_frames_total(self.registry),
            monotonic=lambda: time.monotonic(),
            clock_trusted=clock_trusted,
            power_issues_since=power_issues_since,
        )

        self._sample_flush = SampleFlushOrchestrator(
            registry=self.registry,
            gps_monitor=self.gps_monitor,
            processor=self.processor,
            analysis_settings_snapshot=self._recording_session.recording_analysis_settings_snapshot,
            default_sample_rate_hz=self.default_sample_rate_hz,
            sensor_metadata_reader=sensor_metadata_reader,
            run_sensor_presentation_resolver=(
                self._recording_session.resolve_run_sensor_presentation
            ),
            lifecycle=self._lifecycle,
            persistence=self._persistence,
            active_frames_total=lambda: _active_frames_total(self.registry),
            current_run_id=lambda: self._run_id,
            monotonic=lambda: time.monotonic(),
        )

        with self._lock:
            self._persistence.reset()

    @property
    def enabled(self) -> bool:
        return self._lifecycle.enabled

    @property
    def last_write_duration_s(self) -> float:
        return self._persistence.last_write_duration_s

    @property
    def max_write_duration_s(self) -> float:
        return self._persistence.max_write_duration_s

    @property
    def _run_id(self) -> str | None:
        return self._lifecycle.run_id

    def _run_id_matches(self, run_id: str) -> bool:
        current = self._lifecycle.current_run
        return current is not None and current.run_id == run_id

    def _analysis_settings_snapshot(self) -> AnalysisSettingsSnapshot:
        if self._settings_reader is not None:
            return self._settings_reader.analysis_settings_snapshot()
        return analysis_settings_snapshot_from_mapping(ANALYSIS_SETTINGS_DEFAULTS)

    def _run_metadata(self, run_id: str, start_time_utc: str) -> RunMetadata:
        session = self._recording_session
        finalize_registry = self._raw_capture_finalize_registry
        run_context = session.run_context_snapshot(run_id)
        run_sensors = session.run_sensor_snapshots_for_run(run_id)
        return build_run_metadata(
            run_id=run_id,
            start_time_utc=start_time_utc,
            analysis_settings_snapshot=run_context.analysis_settings,
            sensor_model=self.sensor_model,
            firmware_version=firmware_version_for_run(self.registry, run_sensors),
            default_sample_rate_hz=self.default_sample_rate_hz,
            metrics_log_hz=self.metrics_log_hz,
            fft_window_size_samples=self.fft_window_size_samples,
            accel_scale_g_per_lsb=self.accel_scale_g_per_lsb,
            active_car_snapshot=run_context.car,
            raw_capture_manifest=finalize_registry.manifest_for_run(run_id),
            raw_capture_finalize=finalize_registry.finalize_for_run(run_id),
            ui_preferences=self._ui_preferences,
            sensor_snapshots=run_sensors,
            guided_phases=session.guided_phases_for_run(run_id),
            start_time_unverified=session.start_time_unverified(run_id),
            start_clock=session.unverified_start_clock(run_id),
            power_issues=session.power_issues(run_id),
        )

    def status(self) -> RunRecorderStatusSnapshot:
        with self._lock:
            enabled = self._lifecycle.enabled
            run_id = self._lifecycle.run_id
            start_time_utc = self._lifecycle.start_time_utc
            start_mono_s = self._lifecycle.start_mono_s
            now_mono_s = time.monotonic()
            no_data_s = self._lifecycle.seconds_without_data(now_mono_s=now_mono_s)
            elapsed_s = (
                max(0.0, now_mono_s - start_mono_s)
                if enabled and start_mono_s is not None
                else None
            )
            last_stop_reason = self._lifecycle.last_stop_reason
            last_run_id = self._lifecycle.last_run_id
            capture_readiness = None
            if not enabled or run_id is None:
                capture_readiness = self._capture_readiness.evaluate(
                    observe_capture_readiness(
                        registry=self.registry,
                        run_context=self._recording_session.live_run_context_snapshot(),
                        speed_provider=self.gps_monitor,
                        sensor_metadata_reader=self._sensor_metadata_reader,
                        now_mono=time.monotonic(),
                    )
                )
        persist = self._persistence.status_snapshot()
        post_snapshot = self.post_analysis.snapshot()
        return RunRecorderStatusSnapshot(
            enabled=enabled,
            run_id=run_id,
            write_error=persist.write_error,
            analysis_in_progress=self.post_analysis.is_active,
            start_time_utc=start_time_utc,
            elapsed_s=elapsed_s,
            samples_written=persist.written_sample_count,
            samples_dropped=persist.dropped_sample_count,
            raw_samples_written=self.raw_capture.written_sample_count,
            last_completed_run_id=post_snapshot.last_completed_run_id,
            last_completed_run_error=post_snapshot.last_completed_error,
            capture_readiness=capture_readiness,
            last_stop_reason=last_stop_reason,
            last_run_id=last_run_id,
            guided_phase=self._recording_session.current_guided_phase(),
            guided_phases_completed=self._recording_session.completed_guided_phases(),
            guided_brake_stops=self._recording_session.guided_brake_stops(),
            no_data_s=None if no_data_s is None else round(no_data_s, 1),
            no_data_timeout_s=self._lifecycle.no_data_timeout_s,
        )

    def mark_guided_phase(self, phase: GuidedPhaseName | None) -> RunRecorderStatusSnapshot:
        """Mark the guided test-drive step the driver starts now (``None`` ends the test)."""
        self._recording_session.mark_guided_phase(phase)
        return self.status()

    def health_snapshot(self) -> RunRecorderHealthSnapshot:
        return build_run_recorder_health_snapshot(
            history_db=self._history_db,
            persistence=self._persistence,
            post_analysis=self.post_analysis,
            logger=LOGGER,
        )

    def _log_run_lifecycle_event(
        self,
        *,
        action: str,
        run_id: str,
        start_time_utc: str,
        end_time_utc: str | None = None,
        stop_reason: str | None = None,
        samples_written: int | None = None,
        samples_dropped: int | None = None,
    ) -> None:
        extra: dict[str, object] = {
            "event": "run_lifecycle",
            "run_action": action,
            "run_id": run_id,
            "start_time_utc": start_time_utc,
        }
        if end_time_utc is not None:
            extra["end_time_utc"] = end_time_utc
        if stop_reason is not None:
            extra["stop_reason"] = stop_reason
        if samples_written is not None:
            extra["samples_written"] = samples_written
        if samples_dropped is not None:
            extra["samples_dropped"] = samples_dropped
        LOGGER.info("run_lifecycle", extra=log_extra(**extra))

    def _finalize_active_run_locked(self, *, reason: str) -> ActiveRunFinalizeResult:
        return finalize_active_run(
            run_id=self._run_id,
            start_time_utc=self._lifecycle.start_time_utc,
            end_time_utc=self._recording_session.unverified_end_time_utc(),
            stop_reason=reason,
            ingest_drop_losses=self._recording_session.ingest_drop_losses(),
            sample_flush=self._sample_flush,
            persistence=self._persistence,
            raw_capture=self.raw_capture,
            record_raw_capture_finalize_result=self._raw_capture_finalize_registry.record_result,
            record_finalization_stage_results=self._persistence.update_finalization_stage_results,
            logger=LOGGER,
        )

    def start_recording(self) -> RunRecorderStatusSnapshot:
        completed_run_id: str | None = None
        lifecycle_events: list[
            tuple[str, str, str, str | None, str | None, int | None, int | None]
        ] = []
        with self._lock:
            if self._lifecycle.shutdown_requested:
                LOGGER.info(
                    "Ignoring start_recording() while metrics logger shutdown is in progress.",
                )
                return self.status()
            if self.enabled and self._run_id:
                finalize_result = self._finalize_active_run_locked(reason="restart")
                completed_run_id = finalize_result.run_id_to_analyze
                if (
                    finalize_result.run_id is not None
                    and finalize_result.persistence_snapshot is not None
                ):
                    lifecycle_events.append(
                        (
                            "stopped",
                            finalize_result.run_id,
                            finalize_result.start_time_utc,
                            finalize_result.end_time_utc,
                            "restart",
                            finalize_result.persistence_snapshot.written_sample_count,
                            finalize_result.persistence_snapshot.dropped_sample_count,
                        )
                    )
            started_run = self._recording_session.start_new_run()
            lifecycle_events.append(
                (
                    "started",
                    started_run.run_id,
                    started_run.start_time_utc,
                    None,
                    None,
                    None,
                    None,
                )
            )
            result = self.status()
        for (
            event_action,
            event_run_id,
            event_start_time_utc,
            event_end_time_utc,
            event_stop_reason,
            event_samples_written,
            event_samples_dropped,
        ) in lifecycle_events:
            self._log_run_lifecycle_event(
                action=event_action,
                run_id=event_run_id,
                start_time_utc=event_start_time_utc,
                end_time_utc=event_end_time_utc,
                stop_reason=event_stop_reason,
                samples_written=event_samples_written,
                samples_dropped=event_samples_dropped,
            )
        if completed_run_id and self._history_db is not None:
            self.post_analysis.schedule(completed_run_id)
        return result

    def stop_recording(
        self,
        *,
        _only_if_run_id: str | None = None,
        reason: RecordingStopReason = "manual",
    ) -> RunRecorderStatusSnapshot:
        lifecycle_event: (
            tuple[str, str, str, str | None, str | None, int | None, int | None] | None
        ) = None
        with self._lock:
            if _only_if_run_id is not None and self._run_id != _only_if_run_id:
                return self.status()
            finalize_result = self._finalize_active_run_locked(reason=reason)
            run_id_to_analyze = finalize_result.run_id_to_analyze
            if (
                finalize_result.run_id is not None
                and finalize_result.persistence_snapshot is not None
            ):
                lifecycle_event = (
                    "stopped",
                    finalize_result.run_id,
                    finalize_result.start_time_utc,
                    finalize_result.end_time_utc,
                    reason,
                    finalize_result.persistence_snapshot.written_sample_count,
                    finalize_result.persistence_snapshot.dropped_sample_count,
                )
            self._lifecycle.stop(reason=reason)
            self._persistence.end_run()
            self._recording_session.clear_stopped_run()
        if lifecycle_event is not None:
            (
                event_action,
                event_run_id,
                event_start_time_utc,
                event_end_time_utc,
                event_stop_reason,
                event_samples_written,
                event_samples_dropped,
            ) = lifecycle_event
            self._log_run_lifecycle_event(
                action=event_action,
                run_id=event_run_id,
                start_time_utc=event_start_time_utc,
                end_time_utc=event_end_time_utc,
                stop_reason=event_stop_reason,
                samples_written=event_samples_written,
                samples_dropped=event_samples_dropped,
            )
        if run_id_to_analyze and self._history_db is not None:
            self.post_analysis.schedule(run_id_to_analyze)
        # After scheduling, so the stopped run's analysis is visible: with no earlier
        # completed run the response would otherwise read as idle.
        return self.status()

    def shutdown_report(self, timeout_s: float = 30.0) -> RecorderShutdownReport:
        with self._lock:
            active_run_id_before_stop = self._run_id
        self._lifecycle.shutdown_requested = True
        try:
            final_status = self.stop_recording(reason="shutdown")
            analysis_completed = self.post_analysis.wait(timeout_s)
            health = self.health_snapshot()
            if not analysis_completed:
                self.post_analysis.shutdown(timeout_s=1.0)
            self.raw_capture.shutdown(timeout_s=1.0)
            return RecorderShutdownReport(
                completed=analysis_completed,
                active_run_id_before_stop=active_run_id_before_stop,
                analysis_queue_depth=health["analysis_queue_depth"],
                analysis_active_run_id=health["analysis_active_run_id"],
                analysis_queue_oldest_age_s=health["analysis_queue_oldest_age_s"],
                analysis_in_progress=health["analysis_in_progress"],
                write_error=health["write_error"],
                final_status=final_status,
            )
        finally:
            self._lifecycle.shutdown_requested = False

    def _handle_late_raw_capture_finalize_result(
        self,
        run_id: str,
        result: RawCaptureFinalizeResult,
    ) -> None:
        with self._lock:
            finalized = self._raw_capture_finalize_registry.record_late_result(run_id, result)
            if finalized is None:
                return
        if not self._persistence.update_raw_capture_finalize(run_id, finalized):
            LOGGER.warning(
                "late_raw_capture_finalize_metadata_update_failed",
                extra=log_extra(
                    event="late_raw_capture_finalize_metadata_update_failed",
                    run_id=run_id,
                    raw_capture_finalize_status=result.status,
                    raw_capture_error=result.error,
                ),
            )
            return
        if self._history_db is not None:
            LOGGER.info(
                "late_raw_capture_finalize_scheduling_post_analysis",
                extra=log_extra(
                    event="late_raw_capture_finalize_scheduling_post_analysis",
                    run_id=run_id,
                    raw_capture_finalize_status=result.status,
                ),
            )
            self.post_analysis.schedule(run_id)

    def flush_tick(self) -> tuple[str | None, AutoStopReason | None]:
        """Append one tick of live samples to the active run.

        Returns the active run id (``None`` when idle) and why the run should
        auto-stop now, if it should; ``run()`` calls this at ``metrics_log_hz``.
        The recorder lock is not held during the I/O-heavy work.
        """
        with self._lock:
            snapshot = self._lifecycle.snapshot()
            if snapshot is None:
                return None, None
            live_start_mono_s = self._recording_session.live_start_mono_s
        timestamp_utc = utc_now_iso()
        t_s = max(0.0, time.monotonic() - live_start_mono_s)
        live_rows = self._sample_flush.build_sample_records(
            run_id=snapshot.run_id,
            t_s=t_s,
            timestamp_utc=timestamp_utc,
            run_start_mono_s=live_start_mono_s,
        )
        speeds = [row.speed_kmh for row in live_rows if row.speed_kmh is not None]
        if speeds:
            # Rows of one tick share a timestamp; their mean speed stands for it, as
            # in the analysis's speed series.
            self._recording_session.observe_speed(t_s, sum(speeds) / len(speeds))
        auto_stop_reason = self._sample_flush.append_records(
            snapshot.run_id,
            snapshot.start_time_utc,
            live_start_mono_s,
            prebuilt_rows=live_rows,
        )
        return snapshot.run_id, auto_stop_reason

    async def run(
        self,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        """Drive the periodic live-sample flush loop at ``metrics_log_hz``."""
        interval = 1.0 / self.metrics_log_hz
        deadline = monotonic()
        while True:
            await self._run_tick()
            now = monotonic()
            deadline = next_tick_deadline(deadline, interval, now)
            await sleep(max(0.0, deadline - now))

    async def _run_tick(self) -> None:
        """Flush one tick, auto-stop the run if it should stop, and track tick errors."""
        try:
            run_id, auto_stop_reason = await asyncio.wait_for(
                asyncio.to_thread(self.flush_tick),
                timeout=_DB_THREAD_TIMEOUT_S,
            )
            if run_id is not None and auto_stop_reason is not None:
                if auto_stop_reason == "max_duration":
                    LOGGER.info(
                        "Auto-stopping run %s at the %.0f s recording limit",
                        run_id,
                        self._lifecycle.max_duration_s,
                    )
                else:
                    LOGGER.info(
                        "Auto-stopping run %s: no sensor data for %.0f s",
                        run_id,
                        self._lifecycle.no_data_timeout_s,
                    )
                await asyncio.wait_for(
                    asyncio.to_thread(
                        self.stop_recording,
                        _only_if_run_id=run_id,
                        reason=auto_stop_reason,
                    ),
                    timeout=_DB_THREAD_TIMEOUT_S,
                )
            # A good tick clears the last tick's timeout, not a write error.
            if self._persistence.last_write_error == _DB_TIMEOUT_ERROR:
                self._persistence.clear_last_write_error()
        except TimeoutError:
            self._persistence.set_last_write_error(_DB_TIMEOUT_ERROR)
            LOGGER.warning(
                "Metrics logger DB call exceeded %.1fs timeout; skipping tick.",
                _DB_THREAD_TIMEOUT_S,
            )


def _snapshot_raw_capture_sensor_sync(
    registry: SensorRegistry,
    sensor_ids: tuple[str, ...],
) -> dict[str, RawCaptureSensorClockSync]:
    observed_monotonic_us = int(round(time.monotonic() * 1_000_000.0))
    snapshot: dict[str, RawCaptureSensorClockSync] = {}
    for sensor_id in sensor_ids:
        record = registry.get(sensor_id)
        if record is None:
            snapshot[sensor_id] = RawCaptureSensorClockSync(
                clock_domain="unverified",
                proof_state="missing_registry_record",
                observed_monotonic_us=observed_monotonic_us,
                max_sync_age_us=_RAW_CAPTURE_MAX_SYNC_AGE_US,
                max_sync_rtt_us=_RAW_CAPTURE_MAX_SYNC_RTT_US,
            )
            continue
        sync_offset_us = _int_attr(record, "sync_offset_us")
        sync_rtt_us = _int_attr(record, "sync_rtt_us")
        last_sync_monotonic_us = _int_attr(record, "last_sync_monotonic_us")
        proof_state = _raw_capture_clock_proof_state(
            observed_monotonic_us=observed_monotonic_us,
            last_sync_monotonic_us=last_sync_monotonic_us,
            sync_offset_us=sync_offset_us,
            sync_rtt_us=sync_rtt_us,
            timing_degraded=record.timing_guard.degraded,
        )
        snapshot[sensor_id] = RawCaptureSensorClockSync(
            clock_domain="server_monotonic" if proof_state == "verified" else "unverified",
            proof_state=proof_state,
            observed_monotonic_us=observed_monotonic_us,
            last_sync_monotonic_us=last_sync_monotonic_us,
            sync_offset_us=sync_offset_us,
            sync_rtt_us=sync_rtt_us,
            max_sync_age_us=_RAW_CAPTURE_MAX_SYNC_AGE_US,
            max_sync_rtt_us=_RAW_CAPTURE_MAX_SYNC_RTT_US,
        )
    return snapshot


def _raw_capture_clock_proof_state(
    *,
    observed_monotonic_us: int,
    last_sync_monotonic_us: int | None,
    sync_offset_us: int | None,
    sync_rtt_us: int | None,
    timing_degraded: bool,
) -> RawCaptureClockProofState:
    if sync_offset_us is None or sync_rtt_us is None or last_sync_monotonic_us is None:
        return "missing_sync"
    # A sync acknowledged after the proof's clock reading (the ACK, on the event
    # loop, can land while a finalize thread takes the proof) is the freshest there is.
    if (observed_monotonic_us - last_sync_monotonic_us) > _RAW_CAPTURE_MAX_SYNC_AGE_US:
        return "stale_sync"
    if sync_rtt_us > _RAW_CAPTURE_MAX_SYNC_RTT_US:
        return "high_rtt"
    if timing_degraded:
        # Synced, but its stamps fall behind real time or its rate is off
        # (``SensorTimingGuard``): the offset does not make them trustworthy.
        return "timing_unreliable"
    return "verified"


def _int_attr(value: object, name: str) -> int | None:
    raw_value = getattr(value, name, None)
    return int(raw_value) if isinstance(raw_value, int) else None


def _active_frames_total(registry: SensorRegistry) -> int:
    """The total frame count across the connected sensors."""
    _get = registry.get
    return sum(
        int(record.frames_total)
        for sensor_id in registry.active_sensor_ids()
        if (record := _get(sensor_id)) is not None
    )


def next_tick_deadline(deadline: float, interval: float, now: float) -> float:
    """When the tick after the one due at *deadline* is due, on the monotonic clock.

    One interval after the previous deadline, so a tick's own work does not
    stretch the period: rows come at ``metrics_log_hz``, not slower. A tick that
    overran the next deadline by more than an interval resyncs to *now* instead
    of bursting through the ticks it missed.
    """
    next_deadline = deadline + interval
    return now if now - next_deadline > interval else next_deadline
