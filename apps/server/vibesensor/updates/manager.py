"""Public updater API: start/cancel an update job and supervise its task."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from vibesensor.common.exceptions import UpdateCleanupError, UpdateError
from vibesensor.common.structured_logging import log_extra
from vibesensor.updates.job import UpdateJob
from vibesensor.updates.models import (
    UpdateJobStatus,
    UpdateRequest,
    UpdateTransport,
    UsbInternetStatus,
    validate_update_request,
)
from vibesensor.updates.status.tracker import UpdateStatusTracker
from vibesensor.updates.usb_status import UsbInternetStatusService

LOGGER = logging.getLogger(__name__)


class UpdateManager:
    """Own update start/cancel/recovery and the supervised update-job task lifecycle."""

    def __init__(
        self,
        *,
        status: UpdateStatusTracker,
        job: UpdateJob,
        usb_status_service: UsbInternetStatusService,
        timeout_s: float,
        task_name: str = "system-update",
        flash_running: Callable[[], bool] = lambda: False,
    ) -> None:
        self._status = status
        # An update refreshes the firmware cache a flash reads and restarts the
        # server, which cancels a flash mid-write: the two never overlap.
        self._flash_running = flash_running
        self._job = job
        self._usb_status_service = usb_status_service
        self._timeout_s = timeout_s
        self._task_name = task_name
        self._task: asyncio.Task[None] | None = None

    @property
    def status(self) -> UpdateJobStatus:
        return self._status.status

    @property
    def job_task(self) -> asyncio.Task[None] | None:
        return self._task

    @property
    def running(self) -> bool:
        """Whether an update job is in progress."""
        return self._task is not None and not self._task.done()

    @property
    def holds_off_flash(self) -> bool:
        """Whether an ESP flash must wait: an update runs, or its restart is scheduled.

        The restart ends this process about 2 s after a successful update, which
        would cancel a flash started in between mid-write.
        """
        return self.running or self._job.restart_scheduled

    async def get_usb_internet_status(self) -> UsbInternetStatus:
        return await self._usb_status_service.snapshot(activate=True)

    def start(
        self,
        ssid: str | None = None,
        password: str = "",
        *,
        transport: UpdateTransport = UpdateTransport.wifi,
    ) -> None:
        request = validate_update_request(ssid, password, transport=transport)
        if self.running:
            raise UpdateError("Update already in progress", status="conflict")
        if self._flash_running():
            raise UpdateError(
                "An ESP flash is in progress; start the update once it has finished",
                status="conflict",
            )
        self._status.start_job(request)
        self._status.track_secret(request.password)
        self._task = asyncio.get_running_loop().create_task(
            self._run_managed_workflow(request),
            name=self._task_name,
        )

    def cancel(self) -> bool:
        if self._task is None or self._task.done():
            return False
        self._task.cancel()
        return True

    async def startup_recover(self) -> None:
        await self._job.recover_interrupted()

    async def _run_managed_workflow(self, request: UpdateRequest) -> None:
        workflow_task = asyncio.create_task(
            self._job.run(request=request),
            name=f"{self._task_name}-workflow",
        )
        try:
            await asyncio.wait_for(
                asyncio.shield(workflow_task),
                timeout=self._timeout_s,
            )
        except UpdateCleanupError as exc:
            if str(exc).startswith("Cleanup failed after cancellation:"):
                self._status.fail_cancelled_cleanup_failed(exc)
                return
            self._status.fail_cleanup_failed(exc)
            raise
        except UpdateError as exc:
            self._status.fail_from_error(exc, default_phase="workflow")
            return
        except TimeoutError:
            workflow_task.cancel()
            cleanup_error = await _await_cancelled_workflow_cleanup(workflow_task)
            if cleanup_error is not None:
                self._status.fail_timeout_cleanup_failed(
                    cleanup_error,
                    timeout_s=self._timeout_s,
                )
            else:
                self._status.fail_timeout(timeout_s=self._timeout_s)
        except asyncio.CancelledError:
            workflow_task.cancel()
            cleanup_error = await _await_cancelled_workflow_cleanup(workflow_task)
            if cleanup_error is not None:
                self._status.fail_cancelled_cleanup_failed(cleanup_error)
            else:
                self._status.fail_cancelled()
            raise
        except Exception as exc:
            # A bug or an error type the flow does not expect: the job still ends
            # as failed with an issue and a traceback in the journal, and the
            # task's exception is consumed here instead of waiting for the next job.
            LOGGER.exception(
                "update: unexpected error",
                extra=log_extra(
                    event="update_unexpected_error",
                    update_phase=self._status.status.phase.value,
                ),
            )
            self._status.fail_unexpected(exc)
        finally:
            self._status.clear_secrets()
            self._status.finish_cleanup()


async def _await_cancelled_workflow_cleanup(
    workflow_task: asyncio.Task[None],
) -> UpdateCleanupError | None:
    try:
        await workflow_task
    except UpdateCleanupError as exc:
        return exc
    except asyncio.CancelledError:
        return None
    except Exception as exc:
        LOGGER.exception(
            "update: unexpected error while cleaning up a cancelled update",
            extra=log_extra(event="update_unexpected_cleanup_error", update_phase="cleanup"),
        )
        return UpdateCleanupError(
            f"Cleanup failed after cancellation: {type(exc).__name__}: {exc}",
            phase="cleanup",
        )
    return None
