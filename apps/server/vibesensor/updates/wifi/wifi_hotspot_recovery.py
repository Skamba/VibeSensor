"""Take the Pi's own hotspot down for an update, and bring it back afterwards."""

from __future__ import annotations

import asyncio

from vibesensor.common.command_result import CommandResult
from vibesensor.updates.runner import (
    NMCLI_TIMEOUT_S,
    UpdateCommandExecutor,
)
from vibesensor.updates.status.tracker import UpdateStatusTracker
from vibesensor.updates.wifi.wifi_uplink_setup import UPLINK_CONNECTION_NAME

__all__ = ["UpdateHotspot"]

HOTSPOT_RESTORE_RETRIES = 3
HOTSPOT_RESTORE_DELAY_S = 2.0


class UpdateHotspot:
    """Stop and restore the hotspot around an update that needs its radio."""

    __slots__ = ("_ap_con_name", "_commands", "_status")

    def __init__(
        self,
        *,
        commands: UpdateCommandExecutor,
        status: UpdateStatusTracker,
        ap_con_name: str,
    ) -> None:
        self._commands = commands
        self._status = status
        self._ap_con_name = ap_con_name

    async def stop(self) -> None:
        self._status.log("Stopping hotspot...")
        result = await self._connection("down", self._ap_con_name, phase="stopping_hotspot")
        if result.returncode != 0:
            self._status.log("Hotspot down returned non-zero; may already be inactive")

    async def restore(self) -> bool:
        """Remove the transient uplink and bring the hotspot back up, with retries."""

        failures: list[str] = []
        for action in ("down", "delete"):
            result = await self._connection(action, UPLINK_CONNECTION_NAME)
            if result.returncode != 0:
                failures.append(
                    f"connection {action} {UPLINK_CONNECTION_NAME} failed "
                    f"(rc={result.returncode}): {result.failure_reason}"
                )
        if failures:
            self._status.log(
                "Transient uplink cleanup failed before hotspot restore; "
                f"attempting AP recovery anyway ({'; '.join(failures)})",
            )
        for attempt in range(1, HOTSPOT_RESTORE_RETRIES + 1):
            if attempt > 1:
                await asyncio.sleep(HOTSPOT_RESTORE_DELAY_S)
            result = await self._connection("up", self._ap_con_name)
            if result.returncode == 0:
                self._status.log(f"Hotspot restored on attempt {attempt}")
                return True
            self._status.log(f"Hotspot restore attempt {attempt} failed (rc={result.returncode})")
        self._status.add_issue("restoring_hotspot", "Failed to restore hotspot after retries")
        return False

    async def _connection(self, action: str, name: str, *, phase: str = "restore") -> CommandResult:
        return await self._commands.run(
            ["nmcli", "connection", action, name],
            phase=phase,
            timeout=NMCLI_TIMEOUT_S,
            privileged=True,
        )
