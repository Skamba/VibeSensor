"""Wi-Fi transport: the hotspot's radio joins an uplink for the update, then returns."""

from __future__ import annotations

import asyncio

from vibesensor.common.exceptions import UpdateTransportError
from vibesensor.updates.models import UpdatePhase, UpdateRequest, UpdateState
from vibesensor.updates.runner import UpdateCommandExecutor
from vibesensor.updates.status.tracker import UpdateStatusTracker
from vibesensor.updates.uplink_readiness import wait_for_dns_ready
from vibesensor.updates.wifi.wifi_diagnostics import parse_wifi_diagnostics
from vibesensor.updates.wifi.wifi_hotspot_recovery import UpdateHotspot
from vibesensor.updates.wifi.wifi_uplink_setup import UPLINK_FALLBACK_DNS, UpdateWifiUplink

__all__ = ["UpdateWifiSession"]

_HOTSPOT_MAY_BE_DOWN_PHASES = frozenset(
    {
        UpdatePhase.stopping_hotspot,
        UpdatePhase.connecting_wifi,
        UpdatePhase.checking,
        UpdatePhase.downloading,
        UpdatePhase.installing,
        UpdatePhase.restoring_hotspot,
    }
)


class UpdateWifiSession:
    """Hand the radio from the hotspot to an uplink and back."""

    __slots__ = ("_commands", "_hotspot", "_status", "_uplink")

    def __init__(
        self,
        *,
        commands: UpdateCommandExecutor,
        status: UpdateStatusTracker,
        ap_con_name: str,
        wifi_ifname: str,
    ) -> None:
        self._commands = commands
        self._status = status
        self._hotspot = UpdateHotspot(commands=commands, status=status, ap_con_name=ap_con_name)
        self._uplink = UpdateWifiUplink(commands=commands, status=status, wifi_ifname=wifi_ifname)

    async def prepare(self, request: UpdateRequest) -> None:
        self._status.transition(UpdatePhase.stopping_hotspot)
        await self._hotspot.stop()
        self._status.transition(UpdatePhase.connecting_wifi)
        assert request.ssid is not None  # noqa: S101
        self._status.log(f"Connecting to Wi-Fi network: {request.ssid}")
        await self._uplink.connect(request.ssid, request.password)
        self._status.log(
            f"Wi-Fi connected successfully (client DNS fallback={UPLINK_FALLBACK_DNS})"
        )
        await wait_for_dns_ready(
            self._commands,
            self._status,
            phase=UpdatePhase.connecting_wifi,
            subject="uplink",
            failure_message="Connected to Wi-Fi, but internet/DNS is not ready",
        )

    async def abort_preparation(self) -> None:
        """Bring the hotspot back after a failed or cancelled ``prepare``."""

        await self._recover_hotspot("prepare_abort", "transport preparation failure")

    async def recover_interrupted_update(self) -> None:
        """Bring the hotspot back after a server restart interrupted an update."""

        await self._recover_hotspot("startup_recover", "interrupted update")

    async def _recover_hotspot(self, log_prefix: str, cause: str) -> None:
        self._status.log(f"{log_prefix}: restoring hotspot")
        if await self._hotspot.restore():
            self._status.log(f"{log_prefix}: hotspot restored successfully")
            return
        self._status.add_issue("cleanup", f"Failed to restore hotspot after {cause}")
        self._status.log(f"{log_prefix}: hotspot restore failed")

    async def complete_success(self) -> None:
        """Bring the hotspot back before the update is reported as successful."""

        self._status.transition(UpdatePhase.restoring_hotspot)
        self._status.log("Restoring hotspot...")
        if not await self._hotspot.restore():
            raise UpdateTransportError(
                "Failed to restore hotspot after update", phase=UpdatePhase.restoring_hotspot
            )

    async def cleanup_after_update(self) -> None:
        """Bring the hotspot back unless ``complete_success`` did; attach Wi-Fi diagnostics."""

        status = self._status.status
        running = status.state is UpdateState.running
        if running or status.phase in _HOTSPOT_MAY_BE_DOWN_PHASES:
            if running:
                self._status.transition(UpdatePhase.restoring_hotspot)
            self._status.log("Restoring hotspot...")
            if not await asyncio.shield(self._hotspot.restore()):
                self._status.add_issue("cleanup", "Failed to restore hotspot during cleanup")
                self._status.log("Cleanup hotspot restore failed")
        for issue in await asyncio.to_thread(parse_wifi_diagnostics):
            self._status.add_issue(issue.phase, issue.message, issue.detail)
