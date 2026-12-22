"""USB transport: an update over an uplink that is already there, such as a tethered phone."""

from __future__ import annotations

from vibesensor.common.exceptions import UpdateTransportError
from vibesensor.updates.models import UpdatePhase, UpdateRequest
from vibesensor.updates.runner import UpdateCommandExecutor
from vibesensor.updates.status.tracker import UpdateStatusTracker
from vibesensor.updates.uplink_readiness import wait_for_dns_ready
from vibesensor.updates.usb_status import UsbInternetStatusService

__all__ = ["UpdateUsbInternetSession"]


class UpdateUsbInternetSession:
    """Check and reuse an existing USB uplink.

    The uplink is not the updater's own, so there is nothing to roll back,
    finish, clean up or recover.
    """

    __slots__ = ("_commands", "_status", "_status_service")

    def __init__(
        self,
        *,
        status_service: UsbInternetStatusService,
        commands: UpdateCommandExecutor,
        status: UpdateStatusTracker,
    ) -> None:
        self._status_service = status_service
        self._commands = commands
        self._status = status

    async def prepare(self, _request: UpdateRequest) -> None:
        phase = UpdatePhase.connecting_usb_internet
        self._status.transition(phase)
        usb = await self._status_service.snapshot(activate=True)
        if not usb.usable:
            raise UpdateTransportError(
                "USB internet detected but not usable"
                if usb.detected
                else "USB internet not detected",
                phase=phase,
                detail=usb.diagnostic,
            )
        self._status.set_uplink_interface(usb.interface_name)
        connection = f" connection '{usb.connection_name}'" if usb.connection_name else ""
        self._status.log(f"Using existing USB internet{connection} on {usb.interface_name}")
        await wait_for_dns_ready(
            self._commands,
            self._status,
            phase=phase,
            subject="USB internet",
            failure_message="USB internet detected, but internet/DNS is not ready",
        )

    async def abort_preparation(self) -> None:
        """Nothing to do."""

    async def complete_success(self) -> None:
        """Nothing to do."""

    async def cleanup_after_update(self) -> None:
        """Nothing to do."""

    async def recover_interrupted_update(self) -> None:
        """Nothing to do."""
