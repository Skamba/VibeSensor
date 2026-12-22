"""One update job: the linear async flow for a single updater run.

``UpdateJob.run`` reads top to bottom:

1. validate prerequisites and prepare the requested transport (Wi-Fi or USB),
2. check the latest server release,
3. either refresh ESP firmware only, or stage a new server release and install
   it into a fresh venv slot that is smoke-tested while the live slot keeps
   running,
4. complete transport success, switch to the new slot, and schedule a backend
   restart (the boot check in ``boot_check.py`` confirms or reverts it),
5. always clean up the transport and refresh runtime details.

``UpdateJob.recover_interrupted`` reports an automatic boot-check revert and
repairs transport state after a server restart interrupted a previous run.
Task supervision (timeouts, cancellation, terminal status) lives in
``manager.py``.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Mapping
from pathlib import Path

from vibesensor.common.exceptions import UpdateCleanupError, UpdateError, UpdateReleaseError
from vibesensor.common.structured_logging import log_extra
from vibesensor.updates.firmware.firmware_refresh import FirmwareRefresher
from vibesensor.updates.models import (
    UpdatePhase,
    UpdateRequest,
    UpdateState,
    UpdateTerminalState,
    UpdateTransport,
)
from vibesensor.updates.release_staging import ServerReleaseStager
from vibesensor.updates.releases.models import ReleaseInfo
from vibesensor.updates.releases.release_fetcher import ServerReleaseFetcher
from vibesensor.updates.releases.version_policy import select_update_release
from vibesensor.updates.runner import UpdateCommandExecutor
from vibesensor.updates.status.runtime_details import collect_runtime_details
from vibesensor.updates.status.tracker import UpdateStatusTracker
from vibesensor.updates.usb_internet import UpdateUsbInternetSession
from vibesensor.updates.validation import validate_prerequisites
from vibesensor.updates.venv_install import ReleaseVenvInstaller
from vibesensor.updates.venv_slots import VenvSlots
from vibesensor.updates.wifi.wifi_session import UpdateWifiSession

__all__ = ["UPDATE_RESTART_UNIT", "UPDATE_SERVICE_NAME", "UpdateJob", "UpdateTransportSession"]

LOGGER = logging.getLogger(__name__)

type UpdateTransportSession = UpdateWifiSession | UpdateUsbInternetSession

UPDATE_RESTART_UNIT = "vibesensor-post-update-restart"
UPDATE_SERVICE_NAME = "vibesensor.service"

_CLEANUP_FAILED_TERMINAL_STATES = frozenset(
    {
        UpdateTerminalState.cleanup_failed,
        UpdateTerminalState.cancelled_cleanup_failed,
        UpdateTerminalState.timeout_cleanup_failed,
    }
)


def _current_server_version() -> str:
    from vibesensor import __version__ as current_version

    return current_version


class UpdateJob:
    """Run one update request end to end and recover interrupted runs."""

    __slots__ = (
        "_commands",
        "_firmware_refresher",
        "_installer",
        "_release_fetcher",
        "_repo",
        "_restart_scheduled",
        "_slots",
        "_stager",
        "_status",
        "_transports",
    )

    def __init__(
        self,
        *,
        status: UpdateStatusTracker,
        commands: UpdateCommandExecutor,
        transports: Mapping[UpdateTransport, UpdateTransportSession],
        release_fetcher: ServerReleaseFetcher,
        stager: ServerReleaseStager,
        firmware_refresher: FirmwareRefresher,
        installer: ReleaseVenvInstaller,
        slots: VenvSlots,
        repo: Path,
    ) -> None:
        self._status = status
        self._commands = commands
        self._transports = transports
        self._release_fetcher = release_fetcher
        self._stager = stager
        self._firmware_refresher = firmware_refresher
        self._installer = installer
        self._slots = slots
        self._repo = repo
        # Set once a restart into the new release is scheduled: this process is
        # about to end, so nothing that must outlive it may start.
        self._restart_scheduled = False

    @property
    def restart_scheduled(self) -> bool:
        """Whether this process has scheduled its own restart into a new release."""
        return self._restart_scheduled

    # -- the update flow ---------------------------------------------------

    async def run(self, request: UpdateRequest) -> None:
        prepared_transport: UpdateTransportSession | None = None
        try:
            await validate_prerequisites(
                commands=self._commands,
                status=self._status,
                slots=self._slots,
                request=request,
            )
            prepared_transport = await self._prepare_transport(request)

            current_version = _current_server_version()
            self._status.transition(UpdatePhase.checking)
            self._status.log("Checking for available updates...")
            latest_release = await self._find_latest_release()
            release = select_update_release(
                current_version=current_version,
                latest_release=latest_release,
            )
            if release is None:
                self._status.log(f"Already up-to-date (version={current_version})")
                await self._refresh_firmware_only(prepared_transport, latest_release.tag)
            else:
                self._status.log(f"Update available: {current_version} → {release.version}")
                await self._install_release(prepared_transport, release)
        finally:
            await self._finalize(prepared_transport, prior_error=sys.exc_info()[1])

    async def _prepare_transport(self, request: UpdateRequest) -> UpdateTransportSession:
        transport = self._transports[request.transport]
        try:
            await transport.prepare(request)
        except BaseException as exc:
            # Any failure or a cancellation part-way through can leave the hotspot
            # stopped; roll back whatever preparation did, then re-raise.
            try:
                await transport.abort_preparation()
            except (OSError, UpdateError) as rollback_error:
                exc.add_note(
                    f"Transport rollback after preparation failure also failed: {rollback_error}"
                )
            raise
        return transport

    async def _find_latest_release(self) -> ReleaseInfo:
        try:
            return await asyncio.to_thread(self._release_fetcher.find_latest_release)
        except (OSError, ValueError) as exc:
            raise UpdateReleaseError(
                f"Failed to check for updates: {exc}",
                phase="checking",
            ) from exc

    async def _refresh_firmware_only(
        self,
        prepared_transport: UpdateTransportSession,
        latest_tag: str,
    ) -> None:
        refresh_result = await self._firmware_refresher.refresh_esp_firmware(
            pinned_tag=latest_tag,
        )
        if not refresh_result.succeeded:
            raise UpdateReleaseError(
                refresh_result.message,
                phase=refresh_result.phase,
                detail=refresh_result.detail,
                log_message="ESP firmware refresh failed; refresh-only update did not complete",
            )
        await prepared_transport.complete_success()
        await self._finish_success("No server update needed; ESP firmware checked")

    async def _install_release(
        self,
        prepared_transport: UpdateTransportSession,
        release: ReleaseInfo,
    ) -> None:
        async with self._stager.stage(release) as staged_release:
            refresh_result = await self._firmware_refresher.refresh_esp_firmware(
                pinned_tag=staged_release.release.tag,
            )
            if not refresh_result.succeeded:
                self._status.add_issue(
                    refresh_result.phase,
                    refresh_result.message,
                    refresh_result.detail,
                )
                self._status.log(
                    "ESP firmware refresh failed; continuing with existing cache",
                )
            self._status.transition(UpdatePhase.installing)
            self._status.log("Installing update...")
            slot = await self._installer.install(
                staged_release.wheel_path,
                staged_release.wheelhouse_dir,
                str(staged_release.release.version),
            )
        await prepared_transport.complete_success()
        self._installer.activate(slot)
        await self._finish_success(f"Update to {slot} installed; restarting into it")

    async def _finish_success(self, message: str) -> None:
        self._status.mark_success(message)
        if not await self._schedule_restart():
            self._status.add_issue(
                "done",
                "Backend restart was not scheduled automatically",
                "Run 'sudo systemctl restart vibesensor.service' manually",
            )
            self._status.log("Automatic backend restart scheduling failed")

    async def _schedule_restart(self) -> bool:
        restart_attempts = [
            [
                "systemd-run",
                "--unit",
                UPDATE_RESTART_UNIT,
                "--on-active=2s",
                "systemctl",
                "restart",
                UPDATE_SERVICE_NAME,
            ],
            ["systemctl", "restart", UPDATE_SERVICE_NAME],
        ]
        for command in restart_attempts:
            result = await self._commands.run(
                command,
                phase="done",
                timeout=30,
                privileged=True,
            )
            if result.returncode == 0:
                self._restart_scheduled = True
                self._status.log("Scheduled backend service restart")
                return True
        return False

    async def _finalize(
        self,
        prepared_transport: UpdateTransportSession | None,
        *,
        prior_error: BaseException | None = None,
    ) -> None:
        """Always clean up the transport and refresh runtime details after a run."""

        try:
            if prepared_transport is not None:
                await self._clean_up_transport(prepared_transport)
            await self._refresh_runtime_details()
        except UpdateCleanupError as exc:
            if prior_error is None:
                raise
            if isinstance(prior_error, asyncio.CancelledError):
                raise UpdateCleanupError(
                    f"Cleanup failed after cancellation: {exc}", phase="cleanup"
                ) from exc
            prior_error.add_note(f"Cleanup also failed: {exc}")

    @staticmethod
    async def _clean_up_transport(transport: UpdateTransportSession) -> None:
        try:
            await transport.cleanup_after_update()
        except (OSError, UpdateError) as exc:
            LOGGER.exception("update: transport cleanup error")
            raise UpdateCleanupError(
                "Transport cleanup failed", phase="cleanup", detail=str(exc)
            ) from exc

    async def _refresh_runtime_details(self) -> None:
        try:
            runtime_details = await asyncio.to_thread(collect_runtime_details, self._repo)
        except (OSError, UpdateError) as exc:
            LOGGER.exception(
                "update: runtime details refresh error",
                extra=log_extra(
                    event="update_runtime_refresh_error",
                    update_phase="cleanup",
                    repo_path=str(self._repo),
                ),
            )
            raise UpdateCleanupError(
                "Runtime details refresh failed",
                phase="cleanup",
                detail=str(exc),
            ) from exc
        self._status.set_runtime(runtime_details)

    # -- startup recovery --------------------------------------------------

    async def recover_interrupted(self) -> None:
        """Report a boot-check revert and recover transport state after a restart."""

        reverted = self._slots.take_reverted()
        if reverted is not None:
            self._status.fail(
                UpdatePhase.installing,
                f"Version {reverted.candidate} did not start healthy; "
                f"reverted to {reverted.previous}",
                reverted.reason,
                log_message=f"Boot check reverted {reverted.candidate}: {reverted.reason}",
                terminal_state=UpdateTerminalState.workflow_failed,
            )
        status = self._status.status
        if status.terminal_state not in _CLEANUP_FAILED_TERMINAL_STATES:
            if status.state != UpdateState.running or status.finished_at is not None:
                return
            self._status.mark_interrupted("Update interrupted by server restart")
        await self._transports[status.transport].recover_interrupted_update()
