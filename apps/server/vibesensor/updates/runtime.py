"""Composition of the canonical updater manager and its update job."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from vibesensor.common.process_settings import (
    load_bootstrap_env_settings,
    load_update_env_settings,
)
from vibesensor.updates.firmware.firmware_refresh import FirmwareRefresher
from vibesensor.updates.job import UpdateJob
from vibesensor.updates.manager import UpdateManager
from vibesensor.updates.models import UpdateValidationConfig
from vibesensor.updates.release_staging import ServerReleaseStager
from vibesensor.updates.releases.models import resolve_release_fetcher_config
from vibesensor.updates.releases.release_fetcher import ServerReleaseFetcher
from vibesensor.updates.runner import (
    CommandRunner,
    UpdateCommandExecutor,
)
from vibesensor.updates.status.payload_codec import UpdateStateStore
from vibesensor.updates.status.runtime_details import collect_runtime_details
from vibesensor.updates.status.tracker import UpdateStatusTracker
from vibesensor.updates.transport.coordinator import UpdateTransportCoordinator
from vibesensor.updates.transport.usb_internet import UpdateUsbInternetSession
from vibesensor.updates.usb_status import UsbInternetStatusService
from vibesensor.updates.validation import MIN_FREE_DISK_BYTES
from vibesensor.updates.venv_install import ReleaseVenvInstaller
from vibesensor.updates.venv_slots import VenvSlots
from vibesensor.updates.wifi.wifi_config import build_default_wifi_config
from vibesensor.updates.wifi.wifi_session import UpdateWifiSession

__all__ = ["UPDATE_TIMEOUT_S", "build_update_manager"]

LOGGER = logging.getLogger(__name__)

UPDATE_TIMEOUT_S = 900
ESP_FIRMWARE_REFRESH_TIMEOUT_S = 240


def build_update_manager(
    *,
    runner: CommandRunner | None = None,
    repo_path: str | None = None,
    ap_con_name: str = "VibeSensor-AP",
    wifi_ifname: str = "wlan0",
    server_port: int = 80,
    history_db_path: Path | None = None,
    db_corruption_detected: Callable[[], bool] = lambda: False,
    state_store: UpdateStateStore | None = None,
    usb_internet_service: UsbInternetStatusService | None = None,
    server_release_fetcher: ServerReleaseFetcher | None = None,
    flash_running: Callable[[], bool] = lambda: False,
) -> UpdateManager:
    active_runner = runner or CommandRunner()
    env_settings = load_update_env_settings()
    bootstrap_settings = load_bootstrap_env_settings()
    repo = Path(repo_path).expanduser() if repo_path else env_settings.repo_path
    slots = VenvSlots(repo / "apps" / "server" / ".venv")
    smoke_config_path = bootstrap_settings.config_path or (
        repo / "apps" / "server" / "config.pi.yaml"
    )
    wifi_config = build_default_wifi_config(
        ap_con_name=ap_con_name,
        wifi_ifname=wifi_ifname,
    )

    active_state_store = state_store or UpdateStateStore()
    status = UpdateStatusTracker(
        state_store=active_state_store,
        status=active_state_store.load(),
    )
    status.set_runtime(collect_runtime_details(repo))
    commands = UpdateCommandExecutor(
        runner=active_runner,
        status=status,
    )

    usb_status_service = usb_internet_service or UsbInternetStatusService(runner=active_runner)
    transport = UpdateTransportCoordinator(
        wifi=UpdateWifiSession(
            commands=commands,
            status=status,
            config=wifi_config,
        ),
        usb_internet=UpdateUsbInternetSession(
            status_service=usb_status_service,
            commands=commands,
            status=status,
            config=wifi_config,
        ),
        logger=LOGGER,
    )

    release_fetcher = server_release_fetcher or ServerReleaseFetcher(
        resolve_release_fetcher_config(),
    )
    job = UpdateJob(
        status=status,
        commands=commands,
        transport=transport,
        release_fetcher=release_fetcher,
        stager=ServerReleaseStager(
            status=status,
            release_fetcher=release_fetcher,
            staging_parent=slots.root,
        ),
        firmware_refresher=FirmwareRefresher(
            commands=commands,
            status=status,
            timeout_s=ESP_FIRMWARE_REFRESH_TIMEOUT_S,
        ),
        installer=ReleaseVenvInstaller(
            commands=commands,
            status=status,
            slots=slots,
            smoke_config=smoke_config_path,
            health_url=f"http://127.0.0.1:{server_port}/api/health",
            history_db_path=history_db_path,
            db_corruption_detected=db_corruption_detected,
        ),
        slots=slots,
        validation_config=UpdateValidationConfig(
            venv_root=slots.root,
            min_free_disk_bytes=MIN_FREE_DISK_BYTES,
        ),
        repo=repo,
    )
    return UpdateManager(
        status=status,
        job=job,
        usb_status_service=usb_status_service,
        timeout_s=UPDATE_TIMEOUT_S,
        flash_running=flash_running,
    )
