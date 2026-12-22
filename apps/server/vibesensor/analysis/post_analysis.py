"""Background post-analysis worker for completed recording runs.

``PostAnalysisWorker`` keeps a queue of run ids and one daemon thread that
analyses them in turn (``analyze_stored_run``), retries passing failures, and
stores a run's lasting failure as its error.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from threading import Event, RLock, Thread
from typing import TYPE_CHECKING

from vibesensor.analysis.post_analysis_executor import (
    PostAnalysisRunner,
    analyze_stored_run,
)
from vibesensor.analysis.post_analysis_loader import RunNotAnalysableError
from vibesensor.analysis.post_analysis_summary import build_post_analysis_summary
from vibesensor.analysis.run_analysis import MissingStrengthMetricsError
from vibesensor.clock.boot import current_boot_id
from vibesensor.common.failure_utils import bounded_failure_message
from vibesensor.common.structured_logging import log_extra

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB

LOGGER = logging.getLogger(__name__)

_WARN_QUEUE_DEPTH = 10
_RETRY_DELAYS_S = (0.5, 1.0, 2.0)
# A run whose analysis crashed the server this many times (each attempt died in
# the boot it started in) is failed instead of started again. An attempt that a
# reboot or power cut ended does not count.
MAX_CRASHED_ANALYSIS_ATTEMPTS = 2


# A storage or memory error may pass, so the analysis is tried again. Anything
# else but a run without usable data is a bug: it fails that run only.
_RETRYABLE_ERRORS = (sqlite3.Error, OSError, MemoryError)


@dataclass(frozen=True, slots=True)
class PostAnalysisHealthSnapshot:
    queue_depth: int
    active_run_id: str | None
    active_started_at: float | None
    oldest_queued_at: float | None
    max_queue_depth: int
    last_completed_run_id: str | None
    last_completed_error: str | None


class PostAnalysisWorker:
    """Threaded worker that runs post-analysis on completed recording runs.

    Parameters
    ----------
    history_db:
        Database handle used to read samples and store analysis results.
    error_callback:
        Called with an error message string whenever a write or analysis
        operation fails.  Typically wired to the persistence coordinator's
        ``last_write_error`` attribute.
    clear_error_callback:
        Called (no args) when an error condition is resolved.
    analysis_runner:
        Builds the stored analysis of a loaded run; tests inject their own.
    after_run:
        Called (no args) after each run's analysis or error is stored; it may
        touch that run again (the run-time corrector re-dates it).
    boot_id:
        Reads the current boot's id, to tell a crash from a reboot (see
        ``HistoryDB.begin_analysis_attempt``).
    """

    def __init__(
        self,
        history_db: HistoryDB | None,
        error_callback: Callable[[str], None] | None = None,
        clear_error_callback: Callable[[], None] | None = None,
        analysis_runner: PostAnalysisRunner = build_post_analysis_summary,
        after_run: Callable[[], object] | None = None,
        boot_id: Callable[[], str | None] = current_boot_id,
    ) -> None:
        self._history_db = history_db
        self._boot_id = boot_id()
        self._error_cb = error_callback or (lambda _msg: None)
        self._clear_error_cb = clear_error_callback or (lambda: None)
        self._analysis_runner = analysis_runner
        self._after_run = after_run or (lambda: None)
        self._lock = RLock()
        # The queued runs, oldest first, and when each was queued.
        self._queue: dict[str, float] = {}
        self._active_run_id: str | None = None
        self._active_started_at: float | None = None
        self._max_queue_depth = 0
        self._last_completed_run_id: str | None = None
        self._last_completed_error: str | None = None
        self._analysis_thread: Thread | None = None
        self._shutdown_event = Event()

    # -- public API -----------------------------------------------------------

    @property
    def is_active(self) -> bool:
        """``True`` when analysis work is queued or in progress."""
        with self._lock:
            worker = self._analysis_thread
            return bool(self._active_run_id or self._queue or (worker and worker.is_alive()))

    @property
    def active_run_id(self) -> str | None:
        """Return the run ID currently being analysed, or ``None``."""
        with self._lock:
            return self._active_run_id

    def snapshot(self) -> PostAnalysisHealthSnapshot:
        """Return queue depth and active-run timing for health reporting."""
        with self._lock:
            return PostAnalysisHealthSnapshot(
                queue_depth=len(self._queue),
                active_run_id=self._active_run_id,
                active_started_at=self._active_started_at,
                oldest_queued_at=next(iter(self._queue.values()), None),
                max_queue_depth=self._max_queue_depth,
                last_completed_run_id=self._last_completed_run_id,
                last_completed_error=self._last_completed_error,
            )

    def schedule(self, run_id: str) -> None:
        """Enqueue *run_id* for background analysis."""
        LOGGER.info("Analysis queued for run %s", run_id)
        with self._lock:
            if self._shutdown_event.is_set():
                LOGGER.info("Ignoring post-analysis schedule for %s during shutdown", run_id)
                return
            if run_id in self._queue or run_id == self._active_run_id:
                return
            self._queue[run_id] = time.time()
            queue_depth = len(self._queue)
            self._max_queue_depth = max(self._max_queue_depth, queue_depth)
            self._ensure_worker_running()
        if queue_depth >= _WARN_QUEUE_DEPTH:
            LOGGER.warning(
                "Post-analysis queue depth reached %d; analysis may be falling behind",
                queue_depth,
            )

    def wait(self, timeout_s: float = 30.0) -> bool:
        """Block until all queued analysis completes or *timeout_s* elapses.

        Returns ``True`` when all work finished, ``False`` on timeout.
        """
        deadline = time.monotonic() + max(0.0, timeout_s)
        while True:
            with self._lock:
                worker = self._analysis_thread
                queued = bool(self._queue)
                active_run = self._active_run_id is not None
                worker_alive = bool(worker and worker.is_alive())
            if not queued and not active_run and not worker_alive:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                LOGGER.warning(
                    "wait_for_post_analysis timed out after %.1fs "
                    "(queued=%s, active=%s, worker_alive=%s)",
                    timeout_s,
                    queued,
                    active_run,
                    worker_alive,
                )
                return False
            if worker is not None and worker_alive:
                worker.join(timeout=min(0.2, remaining))
            else:
                time.sleep(min(0.05, remaining))

    def shutdown(self, timeout_s: float = 5.0) -> bool:
        """Cancel pending post-analysis work and wait briefly for the worker to exit."""
        self._shutdown_event.set()
        with self._lock:
            self._queue.clear()
        return self.wait(timeout_s)

    # -- internals ------------------------------------------------------------

    def _ensure_worker_running(self) -> None:
        """Start a new worker thread if none is alive.

        Must be called while holding ``self._lock``.
        """
        worker = self._analysis_thread
        if worker is None or not worker.is_alive():
            worker = Thread(
                target=self._run_worker_boundary,
                name="metrics-post-analysis-worker",
                daemon=True,
            )
            self._analysis_thread = worker
            worker.start()

    def _run_worker_boundary(self) -> None:
        try:
            self._worker_loop()
        finally:
            with self._lock:
                self._analysis_thread = None
                if not self._shutdown_event.is_set() and self._queue:
                    # A run can be scheduled after the worker decides the queue
                    # is empty but before the thread clears `_analysis_thread`.
                    # Restart immediately so that queued work cannot strand.
                    self._ensure_worker_running()

    def _worker_loop(self) -> None:
        while (run_id := self._start_next()) is not None:
            try:
                self._run_post_analysis(run_id)
                self._after_run()
            except Exception as exc:
                # Fails this run only: the runs queued behind it are analysed as
                # usual, instead of staying 'analyzing' until the next restart.
                LOGGER.exception("Unexpected post-analysis worker bug for run %s", run_id)
                detail = bounded_failure_message(exc)
                self._fail_run(
                    run_id,
                    f"Unexpected post-analysis worker bug: {detail}",
                    reported=f"post-analysis worker bug for run {run_id}: {detail}",
                )
            with self._lock:
                self._active_run_id = None
                self._active_started_at = None

    def _start_next(self) -> str | None:
        """Take the oldest queued run as the active one; None when done or shutting down."""
        with self._lock:
            if self._shutdown_event.is_set() or not self._queue:
                return None
            run_id = next(iter(self._queue))
            del self._queue[run_id]
            self._active_run_id = run_id
            self._active_started_at = time.time()
            return run_id

    def _run_post_analysis(self, run_id: str) -> None:
        """Analyse one run and store the result, or its error once no retry is left."""
        db = self._history_db
        if db is None:
            return
        crashed_attempts = self._begin_attempt(db, run_id)
        if crashed_attempts >= MAX_CRASHED_ANALYSIS_ATTEMPTS:
            self._abandon_run(run_id, crashed_attempts)
            return
        for retry, delay_s in enumerate((*_RETRY_DELAYS_S, None), start=1):
            if self._shutdown_event.is_set():
                return
            try:
                analyze_stored_run(run_id, db, self._analysis_runner)
            except RunNotAnalysableError as exc:
                self._fail_run(run_id, str(exc))
                return
            except (*_RETRYABLE_ERRORS, MissingStrengthMetricsError) as exc:
                reported = f"post-analysis failed for run {run_id}: {exc}"
                if delay_s is None or not isinstance(exc, _RETRYABLE_ERRORS):
                    LOGGER.warning(
                        "Analysis failed for run %s: %s",
                        run_id,
                        exc,
                        exc_info=True,
                        extra=log_extra(
                            event="post_analysis_failed", run_id=run_id, error_message=str(exc)
                        ),
                    )
                    self._fail_run(run_id, str(exc), reported=reported)
                    return
                LOGGER.warning(
                    "Retrying post-analysis for run %s in %.1fs after transient failure "
                    "(retry %d/%d): %s",
                    run_id,
                    delay_s,
                    retry,
                    len(_RETRY_DELAYS_S),
                    exc,
                    exc_info=True,
                    extra=log_extra(
                        event="post_analysis_retryable_failure",
                        run_id=run_id,
                        error_message=str(exc),
                    ),
                )
                self._error_cb(reported)
                if self._shutdown_event.wait(delay_s):
                    return
            else:
                self._mark_completed(run_id, error=None)
                self._clear_error_cb()
                return

    def _begin_attempt(self, db: HistoryDB, run_id: str) -> int:
        """Persist the started attempt; return the earlier ones that crashed (0 if unknown)."""
        try:
            return db.begin_analysis_attempt(run_id, boot_id=self._boot_id)
        except sqlite3.Error:
            LOGGER.warning("Could not count the analysis attempt for run %s", run_id, exc_info=True)
            return 0

    def _abandon_run(self, run_id: str, crashed_attempts: int) -> None:
        """Fail a run whose earlier analysis attempts crashed the server.

        The server restarts after a crash (most likely out of memory on a long
        drive) and re-queues runs still marked analyzing, so without this a run
        that cannot be analysed would crash the server on every start. Attempts a
        reboot or power cut ended are not counted.
        """
        LOGGER.error(
            "Giving up on post-analysis for run %s after %d crashed attempt(s)",
            run_id,
            crashed_attempts,
            extra=log_extra(
                event="post_analysis_abandoned", run_id=run_id, crashed_attempts=crashed_attempts
            ),
        )
        self._fail_run(
            run_id,
            f"Analysis did not finish in {crashed_attempts} attempts: the server stopped "
            "during analysis each time, most likely out of memory. Record a shorter run.",
        )

    def _fail_run(self, run_id: str, error: str, *, reported: str | None = None) -> None:
        """Store *error* as the run's analysis error, and report *reported* as a write error."""
        reports: list[str] = []
        if self._history_db is not None:
            try:
                self._history_db.store_analysis_error(run_id, error)
            except (sqlite3.Error, OSError) as exc:
                LOGGER.warning(
                    "Failed to store analysis error for run %s",
                    run_id,
                    exc_info=True,
                    extra=log_extra(
                        event="post_analysis_error_persist_failed",
                        run_id=run_id,
                        error_message=str(exc),
                    ),
                )
                # Reported too, so the run that stays 'analyzing' (startup
                # re-queues it) shows up in write_error.
                reports.append(f"history store_analysis_error failed for run {run_id}: {exc}")
        if reported is not None:
            reports.append(reported)
        self._mark_completed(run_id, error=error)
        for message in reports:
            self._error_cb(message)

    def _mark_completed(self, run_id: str, *, error: str | None) -> None:
        with self._lock:
            self._last_completed_run_id = run_id
            self._last_completed_error = error
