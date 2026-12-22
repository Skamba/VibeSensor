"""Stores the active run in the history DB, with retries, and counts what was stored."""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import replace
from threading import RLock
from typing import TYPE_CHECKING, Literal

from vibesensor.recording.active_run import ActiveRun
from vibesensor.recording.run_schema import (
    RunFinalizationStageResult,
    RunMetadata,
    RunRawCaptureFinalize,
)
from vibesensor.recording.sensor_frame import SensorFrame

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB

__all__ = [
    "APPEND_RETRY_DELAYS_S",
    "MAX_APPEND_RETRIES",
    "MAX_HISTORY_CREATE_RETRIES",
    "RETRY_COOLDOWN_BASE_S",
    "RunPersistenceWriter",
]

LOGGER = logging.getLogger(__name__)

MAX_HISTORY_CREATE_RETRIES = 5
"""Failed attempts to create a run before a cooldown."""
RETRY_COOLDOWN_BASE_S = 2.0
"""The first cooldown; it doubles with each further one, up to ``_MAX_COOLDOWN_S``."""
_MAX_COOLDOWN_S = 10.0
APPEND_RETRY_DELAYS_S = (0.1, 0.3)
MAX_APPEND_RETRIES = len(APPEND_RETRY_DELAYS_S) + 1


class RunPersistenceWriter:
    """Create, fill and finalize the active run's history record.

    The flush thread writes without the recorder's *lock*, so Stop can finish a run
    during a write; what that write did is then neither counted nor reported.
    Without a *history_db* rows only count as written.
    """

    def __init__(
        self,
        *,
        lock: RLock,
        history_db: HistoryDB | None,
        metadata_builder: Callable[[ActiveRun], RunMetadata],
    ) -> None:
        self._lock = lock
        self._history_db = history_db
        self._metadata_builder = metadata_builder
        self.last_write_error: str | None = None
        self.last_write_duration_s = 0.0
        self.max_write_duration_s = 0.0

    def set_last_write_error(self, message: str | None) -> None:
        self.last_write_error = message

    def ensure_history_run(self, run: ActiveRun) -> None:
        """Create the run's history record unless it exists or a cooldown is on."""
        history_db, writes = self._history_db, run.writes
        if history_db is None or writes.created:
            return
        if writes.create_failures >= MAX_HISTORY_CREATE_RETRIES:
            if time.monotonic() < writes.retry_after_mono_s:
                return
            writes.retry_cycles += 1
            writes.create_failures = 0
            LOGGER.info(
                "Retry cooldown expired for run %s; retrying (cycle %d)",
                run.run_id,
                writes.retry_cycles,
            )
        try:
            try:
                history_db.create_run(run.run_id, run.start_time_utc, self._metadata_builder(run))
            except sqlite3.IntegrityError:
                # create_run runs outside the lock, so the flush thread and Stop
                # can both try it; the loser finds the winner's row. Run ids are
                # unique per run, so that row is this run's.
                if history_db.get_run_metadata(run.run_id) is None:
                    raise
        except (sqlite3.Error, OSError) as exc:
            if run.recording:
                self._note_create_failure(run, exc)
            return
        writes.created = True
        if run.recording:
            self.last_write_error = None

    def _note_create_failure(self, run: ActiveRun, exc: Exception) -> None:
        writes = run.writes
        writes.create_failures += 1
        self.last_write_error = (
            f"history create_run failed (attempt {writes.create_failures}"
            f"/{MAX_HISTORY_CREATE_RETRIES}): {exc}"
        )
        if writes.create_failures < MAX_HISTORY_CREATE_RETRIES:
            LOGGER.warning(
                "Failed to create history run in DB (attempt %d)",
                writes.create_failures,
                exc_info=exc,
            )
            return
        cooldown_s = min(_MAX_COOLDOWN_S, RETRY_COOLDOWN_BASE_S * 2**writes.retry_cycles)
        writes.retry_after_mono_s = time.monotonic() + cooldown_s
        LOGGER.error(
            "Persistent DB failure after %d attempts for run %s — "
            "samples will be dropped until retry in %.1fs",
            writes.create_failures,
            run.run_id,
            cooldown_s,
            exc_info=exc,
        )

    def append_rows(self, run: ActiveRun, rows: list[SensorFrame]) -> None:
        """Store one tick's rows, creating the run first; rows that fail count as dropped."""
        if self._history_db is None:
            self._count(run, written=len(rows))
            return
        self.ensure_history_run(run)
        if not run.writes.created:
            if self._count(run, dropped=len(rows)):
                LOGGER.warning(
                    "Dropping %d sample(s) for run %s: history run not created (fail count %d/%d)",
                    len(rows),
                    run.run_id,
                    run.writes.create_failures,
                    MAX_HISTORY_CREATE_RETRIES,
                )
            return
        for retry_delay_s in (*APPEND_RETRY_DELAYS_S, None):
            write_start_s = time.monotonic()
            try:
                written = self._history_db.append_samples(run.run_id, rows)
                break
            except (sqlite3.Error, OSError) as exc:
                if retry_delay_s is not None:
                    time.sleep(retry_delay_s)
                elif self._count(run, dropped=len(rows)):
                    self._report(f"history append_samples failed: {exc}", run.run_id, exc)
        else:
            return
        write_duration_s = time.monotonic() - write_start_s
        if written <= 0:
            if self._count(run, dropped=len(rows)):
                LOGGER.warning(
                    "History DB rejected %d sample(s) for run %s: it is no longer recording",
                    len(rows),
                    run.run_id,
                )
        elif self._count(run, written=written):
            self.last_write_error = None
        self.last_write_duration_s = write_duration_s
        self.max_write_duration_s = max(self.max_write_duration_s, write_duration_s)

    def _count(self, run: ActiveRun, *, written: int = 0, dropped: int = 0) -> bool:
        """Count rows of a run still recording; whether it was."""
        with self._lock:
            if run.recording:
                run.writes.samples_written += written
                run.writes.samples_dropped += dropped
            return run.recording

    def finalize_run(self, run: ActiveRun, end_time_utc: str) -> bool:
        """Mark the run finished, with its final metadata; False when that failed."""
        # The record is created with the first rows; a run that wrote none still
        # gets its History entry.
        self.ensure_history_run(run)
        if self._history_db is None or not run.writes.created:
            return True
        metadata = self._metadata_builder(run)
        metadata.end_time_utc = end_time_utc
        try:
            finalized = self._history_db.finalize_run(run.run_id, end_time_utc, metadata=metadata)
        except (sqlite3.Error, OSError) as exc:
            return self._report(f"history finalize_run failed: {exc}", run.run_id, exc)
        if not finalized:
            return self._report("history finalize_run skipped due to invalid state", run.run_id)
        self.last_write_error = None
        return True

    def update_raw_capture_finalize(self, run_id: str, finalize: RunRawCaptureFinalize) -> bool:
        """Store the outcome of a raw capture finished after its run was stopped."""
        return self._update_metadata(
            run_id,
            "history metadata update",
            lambda stored: replace(stored, raw_capture_finalize=finalize),
        )

    def update_finalization_stages(
        self, run: ActiveRun, stages: tuple[RunFinalizationStageResult, ...]
    ) -> bool:
        """Store how each finalize step went, whether or not the run could be finalized."""
        if not run.writes.created:
            return False
        # The builder knows no end time; keep the one finalize_run stored.
        return self._update_metadata(
            run.run_id,
            "history finalization stage update",
            lambda stored: replace(
                self._metadata_builder(run),
                end_time_utc=stored.end_time_utc,
                finalization_stages=stages,
            ),
        )

    def _update_metadata(
        self, run_id: str, action: str, change: Callable[[RunMetadata], RunMetadata]
    ) -> bool:
        if self._history_db is None:
            return False
        try:
            stored = self._history_db.get_run_metadata(run_id)
            if stored is None:
                return self._report(f"{action} failed: run {run_id} metadata not found", run_id)
            if not self._history_db.update_run_metadata(run_id, change(stored)):
                return self._report(f"{action} skipped for missing run {run_id}", run_id)
        except (sqlite3.Error, OSError) as exc:
            return self._report(f"{action} failed: {exc}", run_id, exc)
        self.last_write_error = None
        return True

    def _report(self, message: str, run_id: str, exc: Exception | None = None) -> Literal[False]:
        """Show *message* as the write error, in the status and the log."""
        self.last_write_error = message
        LOGGER.warning("%s (run %s)", message, run_id, exc_info=exc)
        return False
