"""Canonical transport lifecycle coordination for updater workflows."""

from __future__ import annotations

import logging

from vibesensor.common.exceptions import UpdateCleanupError, UpdateError
from vibesensor.updates.models import UpdateJobStatus, UpdateRequest, UpdateTransport
from vibesensor.updates.transport.lifecycles import (
    PreparedUpdateTransport,
    UpdateTransportLifecycle,
)

__all__ = ["UpdateTransportCoordinator"]


class UpdateTransportCoordinator:
    """Resolve transport lifecycles, return prepared handles, and wrap cleanup errors."""

    __slots__ = ("_lifecycles", "_logger")

    def __init__(
        self,
        *,
        wifi: UpdateTransportLifecycle,
        usb_internet: UpdateTransportLifecycle,
        logger: logging.Logger,
    ) -> None:
        self._lifecycles: dict[UpdateTransport, UpdateTransportLifecycle] = {
            UpdateTransport.wifi: wifi,
            UpdateTransport.usb_internet: usb_internet,
        }
        self._logger = logger

    async def prepare(self, request: UpdateRequest) -> PreparedUpdateTransport:
        lifecycle = self._lifecycles[request.transport]
        try:
            return await lifecycle.prepare(request)
        except BaseException as exc:
            # Any failure or a cancellation part-way through can leave the hotspot
            # stopped; roll back whatever preparation did, then re-raise.
            await self._abort_preparation(lifecycle, prior_error=exc)
            raise

    async def cleanup_after_update(
        self,
        prepared_transport: PreparedUpdateTransport | None,
    ) -> None:
        if prepared_transport is None:
            return
        try:
            await prepared_transport.cleanup_after_update()
        except (OSError, UpdateError) as exc:
            self._logger.exception("update: transport cleanup error")
            raise UpdateCleanupError(
                "Transport cleanup failed",
                phase="cleanup",
                detail=str(exc),
            ) from exc

    async def recover_interrupted(self, status: UpdateJobStatus) -> None:
        await self._lifecycles[status.transport].recover_interrupted_update(status)

    @staticmethod
    async def _abort_preparation(
        lifecycle: UpdateTransportLifecycle,
        *,
        prior_error: BaseException,
    ) -> None:
        """Roll back a failed preparation; its own failure is a note on *prior_error*."""
        try:
            await lifecycle.abort_preparation()
        except (OSError, UpdateError) as exc:
            prior_error.add_note(
                f"Transport rollback after preparation failure also failed: {exc}",
            )
