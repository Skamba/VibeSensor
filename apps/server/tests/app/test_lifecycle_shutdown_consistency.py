"""Verify lifecycle shutdown logs lingering managed tasks consistently."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from test_support.runtime_lifecycle import fail_on_process_exit

from vibesensor.app.lifecycle import LifecycleManager, LifecycleRuntime
from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
from vibesensor.web.health_state import RuntimeHealthState


def _make_lifecycle(*, update_job_task: asyncio.Task[None] | None = None) -> LifecycleManager:
    health_state = RuntimeHealthState()
    health_state.mark_ready()
    runtime = LifecycleRuntime(
        health_state=health_state,
        history_db_path=None,
        udp_data_host="0.0.0.0",
        udp_data_port=9000,
        shutdown_analysis_timeout_s=5.0,
        registry=MagicMock(),
        processor=MagicMock(),
        ingest_diagnostics=IngestDiagnosticsCollector(),
        control_plane=MagicMock(close=MagicMock()),
        processing_loop=MagicMock(),
        ws_broadcaster=MagicMock(),
        run_recorder=MagicMock(
            shutdown_report=MagicMock(
                return_value=SimpleNamespace(
                    completed=True,
                    analysis_queue_depth=0,
                    analysis_active_run_id=None,
                    analysis_queue_oldest_age_s=None,
                    active_run_id_before_stop=None,
                    write_error=None,
                ),
            ),
        ),
        gps_monitor=MagicMock(),
        gpsd_port=2947,
        obd_runner=MagicMock(),
        update_manager=MagicMock(job_task=update_job_task),
        esp_flash_manager=MagicMock(job_task=None),
        history_db=MagicMock(),
        run_times=MagicMock(),
        power_monitor=MagicMock(),
    )
    return LifecycleManager(
        runtime=runtime,
        start_udp_receiver=MagicMock(),
        exit_process=fail_on_process_exit,
    )


async def _stubborn_task() -> None:
    first_wait = asyncio.Event()
    second_wait = asyncio.Event()
    try:
        await first_wait.wait()
    except asyncio.CancelledError:
        await second_wait.wait()


@pytest.mark.asyncio
async def test_stop_logs_managed_jobs_that_outlive_cancel_timeout(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import vibesensor.app.lifecycle as lifecycle_module

    managed = asyncio.create_task(_stubborn_task(), name="system-update")
    lifecycle = _make_lifecycle(update_job_task=managed)
    await asyncio.sleep(0)

    async def _wait_pending(tasks, timeout):
        del timeout
        await asyncio.sleep(0)
        return set(), set(tasks)

    monkeypatch.setattr(lifecycle_module.asyncio, "wait", _wait_pending)

    try:
        with caplog.at_level(logging.WARNING):
            await lifecycle.stop()

        assert "managed shutdown task(s)" in caplog.text
        assert "system-update" in caplog.text
        assert "lingering tasks" in caplog.text
    finally:
        managed.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await managed
