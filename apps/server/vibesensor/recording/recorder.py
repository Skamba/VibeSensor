"""Starts, fills and stops recordings: the one place that owns the active run."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from threading import RLock
from typing import TYPE_CHECKING
from uuid import uuid4

from vibesensor.analysis.post_analysis import PostAnalysisWorker
from vibesensor.analysis.post_analysis_summary import build_post_analysis_summary
from vibesensor.clock.boot import current_boot_id
from vibesensor.common.structured_logging import log_extra
from vibesensor.common.time_utils import utc_now_iso
from vibesensor.domain.analysis_settings import ANALYSIS_SETTINGS_DEFAULTS
from vibesensor.domain.run_context import RunContextSnapshot
from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
from vibesensor.recording.active_run import (
    ActiveRun,
    AutoStopReason,
    RecordingStopReason,
    RunWriteState,
)
from vibesensor.recording.capture_readiness_evaluator import CaptureReadinessTracker
from vibesensor.recording.capture_readiness_observation import observe_capture_readiness
from vibesensor.recording.finalize_stages import FinalizedRun, finalize_active_run
from vibesensor.recording.persistence_writer import RunPersistenceWriter
from vibesensor.recording.raw_capture import RawCaptureLossStats
from vibesensor.recording.raw_capture_clock_proof import sensor_clock_proof
from vibesensor.recording.raw_capture_writer import RawCaptureFinalizeResult, RunRawCaptureWriter
from vibesensor.recording.run_metadata_builder import build_run_metadata, firmware_version_for_run
from vibesensor.recording.run_schema import (
    MAX_RECORDING_DURATION_S,
    GuidedPhaseName,
    RunMetadata,
    RunRawCaptureFinalize,
)
from vibesensor.recording.run_sensor_snapshot import (
    build_run_sensor_snapshot,
    capture_run_sensor_snapshots,
)
from vibesensor.recording.sample_builder import (
    LIVE_SAMPLE_WINDOW_S,
    build_sample_records,
    recent_sensor_ids,
    sensor_sample_rate_hz,
)
from vibesensor.recording.sensor_frame import SensorFrame
from vibesensor.recording.status_reporting import (
    RunRecorderHealthSnapshot,
    RunRecorderStatusSnapshot,
    build_run_recorder_health_snapshot,
)
from vibesensor.settings.analysis_settings_codec import analysis_settings_snapshot_from_mapping

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB
    from vibesensor.ingest.registry import SensorRecord, SensorRegistry
    from vibesensor.live.processor import SignalProcessor
    from vibesensor.power.monitor import PowerIssue
    from vibesensor.settings.car_settings import CarSettingsService
    from vibesensor.settings.sensor_settings import SensorSettingsService
    from vibesensor.settings.ui_preferences import UiPreferencesService
    from vibesensor.speed.source_coordinator import SpeedSourceService

LOGGER = logging.getLogger(__name__)
_DB_THREAD_TIMEOUT_S = 10.0
_DB_TIMEOUT_ERROR = "metrics logger DB call timed out"

__all__ = ["RecorderShutdownReport", "RunRecorder", "RunRecorderConfig"]


@dataclass(frozen=True, kw_only=True)
class RunRecorderConfig:
    """Static configuration bundle for :class:`RunRecorder`."""

    sensor_model: str
    default_sample_rate_hz: int
    fft_window_size_samples: int
    metrics_log_hz: int = 4
    accel_scale_g_per_lsb: float | None = None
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
    """Records runs: samples to history, raw waveforms to disk, then post-analysis.

    ``run()`` flushes one tick of samples at a time on a worker thread; HTTP
    handlers start, mark and stop runs from other threads. ``_lock`` guards the
    run and is held through a whole start or stop, but not while a tick writes.
    """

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
        clock_trusted: Callable[[], bool] = lambda: True,
        after_analysis: Callable[[], object] | None = None,
        power_issues_since: Callable[[float], tuple[PowerIssue, ...]] = lambda _start_mono_s: (),
    ):
        self._config = config
        self.registry = registry
        self.gps_monitor = gps_monitor
        self.processor = processor
        self._history_db = history_db
        self._settings_reader = settings_reader
        self._sensor_metadata_reader = sensor_metadata_reader
        self._ui_preferences = ui_preferences
        self._clock_trusted = clock_trusted
        self._power_issues_since = power_issues_since
        self._capture_readiness = CaptureReadinessTracker()
        self._lock = RLock()
        # The run being recorded, else the last one until the next starts.
        self._run: ActiveRun | None = None
        self._shutting_down = False
        self._persistence = RunPersistenceWriter(
            lock=self._lock, history_db=history_db, metadata_builder=self._run_metadata
        )
        self.post_analysis = PostAnalysisWorker(
            history_db=history_db,
            error_callback=self._persistence.set_last_write_error,
            clear_error_callback=lambda: self._persistence.set_last_write_error(None),
            analysis_runner=build_post_analysis_summary,
            after_run=after_analysis,
        )
        self.raw_capture = RunRawCaptureWriter(
            # A write-disabled DB (failed quick_check at open) stores no run, so a raw
            # capture written beside it could never be found again: record none there.
            history_db=(
                None if history_db is None or history_db.corruption_detected else history_db
            ),
            ingest_diagnostics=ingest_diagnostics,
            clock_proof=lambda sensor_id: sensor_clock_proof(self.registry, sensor_id),
            late_finalize_callback=self._handle_late_raw_capture_finalize,
        )

    @property
    def metrics_log_hz(self) -> int:
        return self._config.metrics_log_hz

    def _recording_run(self) -> ActiveRun | None:
        run = self._run
        return run if run is not None and run.recording else None

    @property
    def enabled(self) -> bool:
        return self._recording_run() is not None

    @property
    def last_write_duration_s(self) -> float:
        return self._persistence.last_write_duration_s

    @property
    def max_write_duration_s(self) -> float:
        return self._persistence.max_write_duration_s

    # -- status --------------------------------------------------------------

    def status(self) -> RunRecorderStatusSnapshot:
        with self._lock:
            run = self._run
            recording = self._recording_run()
            now_mono_s = time.monotonic()
            post_analysis = self.post_analysis.snapshot()
            return RunRecorderStatusSnapshot(
                enabled=recording is not None,
                run_id=recording.run_id if recording else None,
                write_error=self._persistence.last_write_error,
                analysis_in_progress=self.post_analysis.is_active,
                start_time_utc=recording.start_time_utc if recording else None,
                elapsed_s=now_mono_s - recording.start_mono_s if recording else None,
                samples_written=run.writes.samples_written if run else 0,
                samples_dropped=run.writes.samples_dropped if run else 0,
                raw_samples_written=self.raw_capture.written_sample_count,
                last_completed_run_id=post_analysis.last_completed_run_id,
                last_completed_run_error=post_analysis.last_completed_error,
                capture_readiness=(
                    None
                    if recording
                    else self._capture_readiness.evaluate(
                        observe_capture_readiness(
                            registry=self.registry,
                            run_context=self._live_run_context(),
                            speed_provider=self.gps_monitor,
                            sensor_metadata_reader=self._sensor_metadata_reader,
                            now_mono=now_mono_s,
                        )
                    )
                ),
                last_stop_reason=run.stop_reason if run else None,
                last_run_id=run.run_id if run and not recording else None,
                guided_phase=recording.guided_phase if recording else None,
                guided_phases_completed=recording.guided_phases_completed if recording else (),
                guided_brake_stops=recording.brake_stops.count if recording else 0,
                no_data_s=round(now_mono_s - recording.last_data_mono_s, 1) if recording else None,
                no_data_timeout_s=self._config.no_data_timeout_s,
            )

    def health_snapshot(self) -> RunRecorderHealthSnapshot:
        run = self._run
        return build_run_recorder_health_snapshot(
            history_db=self._history_db,
            post_analysis=self.post_analysis,
            write_error=self._persistence.last_write_error,
            writes=run.writes if run else RunWriteState(),
        )

    # -- start, mark and stop ------------------------------------------------

    def start_recording(self) -> RunRecorderStatusSnapshot:
        """Start a run; one still recording is stopped first and queued for analysis."""
        with self._lock:
            if self._shutting_down:
                LOGGER.info(
                    "Ignoring start_recording() while metrics logger shutdown is in progress.",
                )
                return self.status()
            previous = self._recording_run()
            analyse_previous = previous is not None and self._stop(previous, reason="restart")
            run = self._run = self._new_run()
            self._persistence.set_last_write_error(None)
            self.raw_capture.start_run(
                run.run_id, run_start_monotonic_us=round(run.start_mono_s * 1_000_000.0)
            )
            result = self.status()
        _log_run_lifecycle("started", run)
        if previous is not None and analyse_previous:
            self.post_analysis.schedule(previous.run_id)
        return result

    def _new_run(self) -> ActiveRun:
        sensor_ids = self.registry.active_sensor_ids()
        for sensor_id in sensor_ids:
            self.processor.flush_sensor_buffer(sensor_id, reason="recording run start")
        clock_trusted = self._clock_trusted()
        return ActiveRun(
            run_id=uuid4().hex,
            start_time_utc=utc_now_iso(),
            start_mono_s=time.monotonic(),
            context=self._live_run_context(),
            clock_trusted=clock_trusted,
            boot_id=None if clock_trusted else current_boot_id(),
            sensors=capture_run_sensor_snapshots(
                sensor_ids=sensor_ids,
                registry=self.registry,
                sensor_metadata_reader=self._sensor_metadata_reader,
            ),
            frames_at_start=self._active_frames_total(),
            queue_drops_at_start=self._server_queue_drops(),
        )

    def mark_guided_phase(self, phase: GuidedPhaseName | None) -> RunRecorderStatusSnapshot:
        """Mark the guided test-drive step the driver starts now (``None`` ends the test)."""
        with self._lock:
            run = self._recording_run()
            if run is not None:
                run.mark_guided_phase(phase, time.monotonic())
            return self.status()

    def stop_recording(
        self,
        *,
        _only_if_run_id: str | None = None,
        reason: RecordingStopReason = "manual",
    ) -> RunRecorderStatusSnapshot:
        with self._lock:
            run = self._recording_run()
            if _only_if_run_id is not None and (run is None or run.run_id != _only_if_run_id):
                return self.status()
            analyse = run is not None and self._stop(run, reason=reason)
            self._persistence.set_last_write_error(None)
        if run is not None and analyse:
            self.post_analysis.schedule(run.run_id)
        # After scheduling, so the stopped run's analysis is visible: with no earlier
        # completed run the response would otherwise read as idle.
        return self.status()

    def _stop(self, run: ActiveRun, *, reason: RecordingStopReason) -> bool:
        """End *run*, with the lock held; whether it is ready to be analysed."""
        finalized: FinalizedRun = finalize_active_run(
            run,
            stop_reason=reason,
            ingest_drop_losses=self._ingest_drop_losses(run),
            flush_pending_rows=self._flush_pending_rows,
            persistence=self._persistence,
            raw_capture=self.raw_capture,
        )
        run.stop_reason = reason
        _log_run_lifecycle(
            "stopped",
            run,
            end_time_utc=finalized.end_time_utc,
            stop_reason=reason,
            samples_written=run.writes.samples_written,
            samples_dropped=run.writes.samples_dropped,
        )
        return finalized.ready_for_analysis

    def _handle_late_raw_capture_finalize(
        self, run_id: str, result: RawCaptureFinalizeResult
    ) -> None:
        """Store the raw capture outcome Stop gave up waiting for, then analyse the run."""
        # The lock waits for that Stop, which stores the run before the update here.
        with self._lock:
            updated = self._persistence.update_raw_capture_finalize(
                run_id, _stored_finalize(result)
            )
        if not updated:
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
        LOGGER.info(
            "late_raw_capture_finalize_scheduling_post_analysis",
            extra=log_extra(
                event="late_raw_capture_finalize_scheduling_post_analysis",
                run_id=run_id,
                raw_capture_finalize_status=result.status,
            ),
        )
        self.post_analysis.schedule(run_id)

    def shutdown_report(self, timeout_s: float = 30.0) -> RecorderShutdownReport:
        """Stop the active run and wait at most *timeout_s* for the queued analyses."""
        active_run = self._recording_run()
        self._shutting_down = True
        try:
            final_status = self.stop_recording(reason="shutdown")
            analysis_completed = self.post_analysis.wait(timeout_s)
            health = self.health_snapshot()
            if not analysis_completed:
                self.post_analysis.shutdown(timeout_s=1.0)
            self.raw_capture.shutdown(timeout_s=1.0)
            return RecorderShutdownReport(
                completed=analysis_completed,
                active_run_id_before_stop=active_run.run_id if active_run else None,
                analysis_queue_depth=health["analysis_queue_depth"],
                analysis_active_run_id=health["analysis_active_run_id"],
                analysis_queue_oldest_age_s=health["analysis_queue_oldest_age_s"],
                analysis_in_progress=health["analysis_in_progress"],
                write_error=health["write_error"],
                final_status=final_status,
            )
        finally:
            self._shutting_down = False

    # -- what a run stores ---------------------------------------------------

    def _live_run_context(self) -> RunContextSnapshot:
        """The analysis settings and active car as they are now."""
        if self._settings_reader is None:
            return RunContextSnapshot(
                analysis_settings=analysis_settings_snapshot_from_mapping(
                    ANALYSIS_SETTINGS_DEFAULTS
                )
            )
        return RunContextSnapshot(
            analysis_settings=self._settings_reader.analysis_settings_snapshot(),
            car=self._settings_reader.active_car_snapshot(),
        )

    def _run_metadata(self, run: ActiveRun) -> RunMetadata:
        config = self._config
        with self._lock:
            sensors = tuple(run.sensors[sensor_id] for sensor_id in sorted(run.sensors))
            guided_phases = tuple(run.guided_phases)
        capture = run.raw_capture
        return build_run_metadata(
            run_id=run.run_id,
            start_time_utc=run.start_time_utc,
            analysis_settings_snapshot=run.context.analysis_settings,
            sensor_model=config.sensor_model,
            firmware_version=firmware_version_for_run(self.registry, sensors),
            default_sample_rate_hz=config.default_sample_rate_hz,
            metrics_log_hz=config.metrics_log_hz,
            fft_window_size_samples=config.fft_window_size_samples,
            accel_scale_g_per_lsb=config.accel_scale_g_per_lsb,
            active_car_snapshot=run.context.car,
            raw_capture_manifest=capture.manifest if capture else None,
            raw_capture_finalize=_stored_finalize(capture) if capture else None,
            ui_preferences=self._ui_preferences,
            sensor_snapshots=sensors,
            guided_phases=guided_phases,
            start_time_unverified=not run.clock_trusted,
            start_clock=run.unverified_start_clock,
            power_issues=self._power_issues_since(run.start_mono_s),
        )

    def _active_frames_total(self) -> int:
        """The total frame count across the connected sensors."""
        return sum(
            record.frames_total
            for sensor_id in self.registry.active_sensor_ids()
            if (record := self.registry.get(sensor_id)) is not None
        )

    def _server_queue_drops(self) -> dict[str, int]:
        """Each known sensor's server-side queue drops so far."""
        return {
            snapshot.sensor_id: record.server_queue_drops
            for snapshot in self.registry.sensor_snapshots()
            if (record := self.registry.get(snapshot.sensor_id)) is not None
        }

    def _ingest_drop_losses(self, run: ActiveRun) -> dict[str, RawCaptureLossStats]:
        """The packets the server's own ingest queue dropped during *run*."""
        return {
            sensor_id: RawCaptureLossStats(udp_ingest_queue_drop_count=dropped)
            for sensor_id, total in sorted(self._server_queue_drops().items())
            if (dropped := total - run.queue_drops_at_start.get(sensor_id, 0)) > 0
        }

    # -- sample rows ---------------------------------------------------------

    def _build_rows(
        self, run: ActiveRun, t_s: float, *, max_age_s: float | None = LIVE_SAMPLE_WINDOW_S
    ) -> list[SensorFrame]:
        def presentation(record: SensorRecord, *, sample_rate_hz: int | None) -> tuple[str, str]:
            with self._lock:
                sensor = run.sensors.get(record.sensor_id)
                if sensor is None:
                    sensor = run.sensors[record.sensor_id] = build_run_sensor_snapshot(
                        record,
                        sample_rate_hz=sample_rate_hz,
                        sensor_metadata_reader=self._sensor_metadata_reader,
                    )
            return sensor.display_name, sensor.location_code

        return build_sample_records(
            run_id=run.run_id,
            t_s=t_s,
            timestamp_utc=utc_now_iso(),
            run_start_mono_s=run.start_mono_s,
            registry=self.registry,
            processor=self.processor,
            speed_provider=self.gps_monitor,
            analysis_settings_snapshot=run.context.analysis_settings,
            default_sample_rate_hz=self._config.default_sample_rate_hz,
            sensor_presentation=presentation,
            live_sample_window_s=max_age_s,
        )

    def flush_tick(self) -> tuple[str | None, AutoStopReason | None]:
        """Append one tick of live samples to the active run.

        Returns the active run id (``None`` when idle) and why the run should
        auto-stop now, if it should; ``run()`` calls this at ``metrics_log_hz``.
        The recorder lock is not held during the I/O-heavy work.
        """
        run = self._recording_run()
        if run is None:
            return None, None
        now_mono_s = time.monotonic()
        t_s = now_mono_s - run.start_mono_s
        rows = self._build_rows(run, t_s)
        speeds = [row.speed_kmh for row in rows if row.speed_kmh is not None]
        frames_total = self._active_frames_total()
        with self._lock:
            if not run.recording:
                return run.run_id, None
            if speeds:
                # Rows of one tick share a timestamp; their mean speed stands for it, as
                # in the analysis's speed series.
                run.observe_speed(t_s, sum(speeds) / len(speeds))
            run.note_frames(frames_total, now_mono_s)
            if not run.writes.created and frames_total <= run.frames_at_start:
                # No frame came in yet: these are metrics from before the run.
                rows = []
            if rows:
                run.last_data_mono_s = now_mono_s
        if rows:
            self._persistence.append_rows(run, rows)
        return run.run_id, run.auto_stop_reason(
            now_mono_s,
            no_data_timeout_s=self._config.no_data_timeout_s,
            max_duration_s=self._config.max_recording_duration_s,
        )

    def _flush_pending_rows(self, run: ActiveRun) -> bool:
        """Store a last tick for frames that came in since the previous one, if any did."""
        if not run.has_unsaved_frames(self._active_frames_total()):
            return False
        # Compute the metrics now: a short run can otherwise miss its first
        # FFT-complete batch, depending on the processing loop's timing.
        self._refresh_metrics(max_age_s=LIVE_SAMPLE_WINDOW_S)
        t_s = time.monotonic() - run.start_mono_s
        rows = self._build_rows(run, t_s)
        if all(row.vibration_strength_db is None for row in rows):
            # The sensors stopped longer ago than the recent-data window (a short
            # simulator run); save the last FFT-complete batch they left.
            self._refresh_metrics(max_age_s=None)
            rows = self._build_rows(run, t_s, max_age_s=None)
        if rows:
            self._persistence.append_rows(run, rows)
        return True

    def _refresh_metrics(self, *, max_age_s: float | None) -> None:
        for sensor_id in recent_sensor_ids(self.registry, self.processor, max_age_s=max_age_s):
            record = self.registry.get(sensor_id)
            if record is not None:
                self.processor.compute_metrics(
                    sensor_id,
                    sample_rate_hz=sensor_sample_rate_hz(
                        record, self.processor, default_hz=self._config.default_sample_rate_hz
                    ),
                )

    # -- the flush loop ------------------------------------------------------

    async def run(self) -> None:
        """Drive the periodic live-sample flush loop at ``metrics_log_hz``."""
        interval = 1.0 / self.metrics_log_hz
        deadline = time.monotonic()
        while True:
            await self._run_tick()
            now = time.monotonic()
            deadline = next_tick_deadline(deadline, interval, now)
            await asyncio.sleep(max(0.0, deadline - now))

    async def _run_tick(self) -> None:
        """Flush one tick, auto-stop the run if it should stop, and track tick errors."""
        try:
            run_id, auto_stop_reason = await asyncio.wait_for(
                asyncio.to_thread(self.flush_tick), timeout=_DB_THREAD_TIMEOUT_S
            )
            if auto_stop_reason is not None:
                if auto_stop_reason == "max_duration":
                    LOGGER.info(
                        "Auto-stopping run %s at the %.0f s recording limit",
                        run_id,
                        self._config.max_recording_duration_s,
                    )
                else:
                    LOGGER.info(
                        "Auto-stopping run %s: no sensor data for %.0f s",
                        run_id,
                        self._config.no_data_timeout_s,
                    )
                await asyncio.wait_for(
                    asyncio.to_thread(
                        self.stop_recording, _only_if_run_id=run_id, reason=auto_stop_reason
                    ),
                    timeout=_DB_THREAD_TIMEOUT_S,
                )
            # A good tick clears the last tick's timeout, not a write error.
            if self._persistence.last_write_error == _DB_TIMEOUT_ERROR:
                self._persistence.set_last_write_error(None)
        except TimeoutError:
            self._persistence.set_last_write_error(_DB_TIMEOUT_ERROR)
            LOGGER.warning(
                "Metrics logger DB call exceeded %.1fs timeout; skipping tick.",
                _DB_THREAD_TIMEOUT_S,
            )


def _stored_finalize(result: RawCaptureFinalizeResult) -> RunRawCaptureFinalize:
    return RunRawCaptureFinalize(
        status=result.status, queue_depth=result.queue_depth, error_summary=result.error
    )


def _log_run_lifecycle(action: str, run: ActiveRun, **details: object) -> None:
    LOGGER.info(
        "run_lifecycle",
        extra=log_extra(
            event="run_lifecycle",
            run_action=action,
            run_id=run.run_id,
            start_time_utc=run.start_time_utc,
            **details,
        ),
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
