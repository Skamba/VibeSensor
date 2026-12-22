"""Composition root: build every runtime service from the loaded config.

``build_runtime()`` is the one place that wires concrete services together.
It returns the services the lifecycle manager starts/stops and the services
the HTTP/WebSocket routes use; both share the same instances.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from vibesensor.app.config_schema import AppConfig
from vibesensor.app.lifecycle import LifecycleRuntime
from vibesensor.clock.browser_clock import BrowserClockCorrector
from vibesensor.clock.run_times import RunTimeCorrector
from vibesensor.common.process_settings import load_update_env_settings
from vibesensor.dsp.constants import (
    FFT_N,
    FFT_UPDATE_HZ,
    SAMPLE_RATE_HZ,
    SPECTRUM_MAX_HZ,
    SPECTRUM_MIN_HZ,
    WAVEFORM_BUFFER_SECONDS,
    WAVEFORM_DISPLAY_HZ,
)
from vibesensor.health.state import RuntimeHealthState
from vibesensor.history.db_quarantine import list_quarantined_databases, open_history_db
from vibesensor.history.exports import HistoryExportService
from vibesensor.history.history_db import HistoryDB
from vibesensor.history.runs import HistoryRunService
from vibesensor.hotspot.constants import HOTSPOT_CON_NAME, HOTSPOT_IFNAME
from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.ingest.sensor_units import ADXL345_SCALE_G_PER_LSB, SENSOR_MODEL
from vibesensor.ingest.udp_control_tx import UDPControlPlane
from vibesensor.live.broadcaster import LiveBroadcaster
from vibesensor.live.processing_loop import ProcessingLoop, ProcessingLoopState
from vibesensor.live.processor import SignalProcessor
from vibesensor.live.ui_constants import UI_HEAVY_PUSH_HZ, UI_PUSH_HZ
from vibesensor.live.ws_payload_projection import LiveWsPayloadProjector
from vibesensor.power.monitor import PowerMonitor
from vibesensor.recording.recorder import RunRecorder, RunRecorderConfig
from vibesensor.report.service import HistoryReportService
from vibesensor.report.view_model import ReportView
from vibesensor.settings.services import build_settings_services
from vibesensor.speed.gps_speed import GPSSpeedMonitor
from vibesensor.speed.obd.service import ObdService
from vibesensor.speed.source_coordinator import SpeedSourceService
from vibesensor.updates.firmware.esp_flash_manager import EspFlashManager
from vibesensor.updates.firmware.firmware_cache import FirmwareCache
from vibesensor.updates.runtime import build_update_manager
from vibesensor.web.history_services import (
    ProjectedHistoryExportService,
    ProjectedHistoryRunService,
)
from vibesensor.web.router import WebServices

LOGGER = logging.getLogger(__name__)

RUN_HISTORY_MIN_FREE_BYTES = 1024 * 1024 * 1024
"""Free space the history keeps on its disk: below it, startup deletes the oldest finished runs.

Runs are kept however old until then. 1 GiB leaves room for the 600 MB an
update needs (``updates/validation.py``) plus many drives of raw capture.
"""


@dataclass(slots=True)
class AppRuntime:
    """Everything ``create_app()`` needs: lifecycle-managed services plus the route services."""

    lifecycle: LifecycleRuntime
    web: WebServices


def _render_report_pdf(view: ReportView) -> bytes:
    """Render a report view to PDF (reportlab is imported on first use)."""
    from vibesensor.report.pdf import render_report_pdf

    return render_report_pdf(view)


def create_history_db(
    config: AppConfig,
    *,
    corruption_reporter: Callable[[str], None] | None = None,
) -> HistoryDB:
    """Open the history DB, recover cut-off runs and free disk space if it runs low.

    A database file this version cannot open is moved aside and replaced by an
    empty one (``history/db_quarantine.py``) instead of failing every start.
    """
    history = open_history_db(
        config.storage.history_db_path,
        corruption_reporter=corruption_reporter,
    )
    if history.corruption_detected:
        LOGGER.error(
            "History DB corruption detected at startup; skipping cut-off-run recovery, "
            "free-space pruning, and "
            "continuing with writes disabled until the DB is repaired.",
        )
        return history
    try:
        # Runs cut off before Stop move to analyzing; build_runtime queues them.
        recovered_runs = history.recover_interrupted_runs()
    except (sqlite3.Error, OSError):
        LOGGER.error("Failed during early startup DB operations; closing DB.", exc_info=True)
        history.close()
        raise
    if recovered_runs:
        LOGGER.warning(
            "Recovered %d run(s) cut off before Stop: %s",
            len(recovered_runs),
            ", ".join(recovered_runs),
        )
    data_dir = Path(config.storage.history_db_path).parent
    try:
        pruned_runs = history.prune_oldest_runs_for_free_space(
            RUN_HISTORY_MIN_FREE_BYTES,
            disk_free_bytes=lambda: shutil.disk_usage(data_dir).free,
        )
    except (sqlite3.Error, OSError):
        LOGGER.warning("Failed to free disk space for the run history at startup", exc_info=True)
    else:
        if pruned_runs:
            LOGGER.warning(
                "Disk below %d MiB free: deleted the %d oldest finished run(s): %s",
                RUN_HISTORY_MIN_FREE_BYTES // (1024 * 1024),
                len(pruned_runs),
                ", ".join(pruned_runs),
            )
    return history


def _boot_state_path(config: AppConfig, name: str) -> Path | None:
    """Per-boot state lives next to the history DB (none for an in-memory DB)."""
    db_path = config.storage.history_db_path
    if str(db_path) == ":memory:":
        return None
    return Path(db_path).parent / name


def _history_db_file(config: AppConfig) -> Path | None:
    """The history DB's file (none for an in-memory DB)."""
    db_path = config.storage.history_db_path
    return None if str(db_path) == ":memory:" else Path(db_path)


def build_runtime(config: AppConfig) -> AppRuntime:
    """Construct all services and return the lifecycle and route services."""
    health_state = RuntimeHealthState()
    history = create_history_db(
        config,
        corruption_reporter=health_state.mark_db_corrupted,
    )
    health_state.history_db_quarantined = list_quarantined_databases(
        Path(config.storage.history_db_path)
    )

    # Speed sources (GPS, OBD) and the selected-source coordination.
    gps_monitor = GPSSpeedMonitor(gps_enabled=config.gps.gps_enabled)
    # Read the clock per call, like the recorder, so one clock times speed and samples.
    obd = ObdService(monotonic=lambda: time.monotonic())
    speed_source = SpeedSourceService(gps_monitor=gps_monitor, obd=obd)

    settings = build_settings_services(history.settings_store(), speed_control=speed_source)

    # Live ingest, processing, broadcast, and recording.
    registry = SensorRegistry()
    processor = SignalProcessor(
        sample_rate_hz=SAMPLE_RATE_HZ,
        waveform_seconds=WAVEFORM_BUFFER_SECONDS,
        waveform_display_hz=WAVEFORM_DISPLAY_HZ,
        fft_n=FFT_N,
        spectrum_min_hz=SPECTRUM_MIN_HZ,
        spectrum_max_hz=SPECTRUM_MAX_HZ,
        accel_scale_g_per_lsb=ADXL345_SCALE_G_PER_LSB,
    )
    control_plane = UDPControlPlane(
        registry=registry,
        bind_host=config.udp.control_host,
        bind_port=config.udp.control_port,
    )
    processing_loop_state = ProcessingLoopState()
    ingest_diagnostics = IngestDiagnosticsCollector()
    processing_loop = ProcessingLoop(
        state=processing_loop_state,
        fft_update_hz=FFT_UPDATE_HZ,
        sample_rate_hz=SAMPLE_RATE_HZ,
        fft_n=FFT_N,
        registry=registry,
        processor=processor,
        control_plane=control_plane,
        ingest_diagnostics=ingest_diagnostics,
    )
    esp_flash_manager = EspFlashManager(
        wifi_ssid=config.ap.ssid,
        wifi_psk=config.ap.psk,
        firmware_cache=FirmwareCache(load_update_env_settings().firmware_cache_dir),
        update_running=lambda: update_manager.holds_off_flash,
    )
    ws_broadcaster = LiveBroadcaster(
        payload_source=LiveWsPayloadProjector(
            registry=registry,
            processor=processor,
            gps_monitor=speed_source,
            gps_enabled=config.gps.gps_enabled,
            settings_reader=settings.car_settings,
            speed_source_reader=settings.speed_source_settings,
            bundled_firmware_version=esp_flash_manager.bundled_firmware_version,
            sensor_metadata_reader=settings.sensor_settings,
        ),
        ingest_diagnostics=ingest_diagnostics,
        push_hz=UI_PUSH_HZ,
        heavy_push_hz=UI_HEAVY_PUSH_HZ,
    )
    browser_clock = BrowserClockCorrector(
        recording=lambda: run_recorder.enabled,
        state_path=_boot_state_path(config, "clock_state.json"),
        after_report=lambda: run_times.correct(),
    )
    run_times = RunTimeCorrector(
        history_db=history,
        clock_trusted=browser_clock.clock_trusted,
        time_zone=lambda: settings.ui_preferences.time_zone,
    )
    power_monitor = PowerMonitor(state_path=_boot_state_path(config, "power_state.json"))
    run_recorder = RunRecorder(
        RunRecorderConfig(
            sensor_model=SENSOR_MODEL,
            default_sample_rate_hz=SAMPLE_RATE_HZ,
            fft_window_size_samples=FFT_N,
            accel_scale_g_per_lsb=ADXL345_SCALE_G_PER_LSB,
            max_recording_duration_s=config.recording.max_duration_s,
        ),
        registry=registry,
        gps_monitor=speed_source,
        processor=processor,
        history_db=history,
        settings_reader=settings.car_settings,
        sensor_metadata_reader=settings.sensor_settings,
        ui_preferences=settings.ui_preferences,
        ingest_diagnostics=ingest_diagnostics,
        clock_trusted=browser_clock.clock_trusted,
        after_analysis=run_times.correct,
        power_issues_since=power_monitor.issues_since,
    )
    run_times.correct()
    if history.corruption_detected:
        # Writes are disabled: neither a re-queue nor an analysis's result can be
        # stored. History lists each analysis as opening it would.
        LOGGER.error("History DB is write-disabled; not re-analysing any run at startup")
        stale_analyzing: list[str] = []
    else:
        outdated = history.requeue_outdated_analyses()
        if outdated:
            LOGGER.info(
                "Re-analysing %d run(s) stored under an older analysis schema", len(outdated)
            )
        stale_analyzing = history.stale_analyzing_run_ids()
    for stale_run_id in stale_analyzing:
        LOGGER.info("Re-queuing stuck analyzing run %s for re-analysis", stale_run_id)
        run_recorder.post_analysis.schedule(stale_run_id)
    if stale_analyzing:
        LOGGER.info("Re-queued %d stuck analyzing run(s)", len(stale_analyzing))

    update_manager = build_update_manager(
        ap_con_name=HOTSPOT_CON_NAME,
        wifi_ifname=HOTSPOT_IFNAME,
        server_port=config.server.port,
        history_db_path=_history_db_file(config),
        db_corruption_detected=lambda: health_state.db_corruption_detected,
        flash_running=lambda: esp_flash_manager.running,
    )
    lifecycle = LifecycleRuntime(
        health_state=health_state,
        history_db_path=config.storage.history_db_path,
        udp_data_host=config.udp.data_host,
        udp_data_port=config.udp.data_port,
        registry=registry,
        processor=processor,
        ingest_diagnostics=ingest_diagnostics,
        control_plane=control_plane,
        processing_loop=processing_loop,
        ws_broadcaster=ws_broadcaster,
        run_recorder=run_recorder,
        gps_monitor=gps_monitor,
        gpsd_port=config.gps.gpsd_port,
        obd_runner=obd,
        update_manager=update_manager,
        esp_flash_manager=esp_flash_manager,
        history_db=history,
        run_times=run_times,
        power_monitor=power_monitor,
    )
    web = WebServices(
        health_state=health_state,
        processing_loop_state=processing_loop_state,
        ingest_diagnostics=ingest_diagnostics,
        registry=registry,
        control_plane=control_plane,
        processor=processor,
        run_recorder=run_recorder,
        ws_broadcaster=ws_broadcaster,
        sensor_settings=settings.sensor_settings,
        car_settings=settings.car_settings,
        ui_preferences=settings.ui_preferences,
        speed_source_settings=settings.speed_source_settings,
        speed_source=speed_source,
        obd=obd,
        run_service=ProjectedHistoryRunService(
            HistoryRunService(history),
            current_car_reader=settings.car_settings,
            speed_unit=lambda: settings.ui_preferences.speed_unit,
        ),
        report_service=HistoryReportService(
            history,
            pdf_renderer=_render_report_pdf,
            time_zone=lambda: settings.ui_preferences.time_zone,
            speed_unit=lambda: settings.ui_preferences.speed_unit,
        ),
        export_service=ProjectedHistoryExportService(
            HistoryExportService(history),
            time_zone=lambda: settings.ui_preferences.time_zone,
        ),
        update_manager=update_manager,
        esp_flash_manager=esp_flash_manager,
        browser_clock=browser_clock,
        power_monitor=power_monitor,
    )
    settings.speed_source_settings.sync_all()
    return AppRuntime(lifecycle=lifecycle, web=web)
