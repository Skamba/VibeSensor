"""Writes the active run's raw waveform chunks to disk on a thread of its own."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import numpy as np

from vibesensor.recording.raw_capture import (
    RawCaptureChunk,
    RawCaptureLossStats,
    RawCaptureManifest,
    RawCaptureSensorClockSync,
)
from vibesensor.recording.run_schema import RawCaptureFinalizeStatus

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB
    from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector

__all__ = ["RawCaptureFinalizeResult", "RunRawCaptureWriter"]

LOGGER = logging.getLogger(__name__)

# Chunks waiting for the disk; past this a chunk is dropped and counted.
_MAX_QUEUED_CHUNKS = 2048
_FINALIZE_WAIT_TIMEOUT_S = 5.0
# Chunks held per sensor until its sample rate is known. The rate comes with the
# sensor's HELLO, every 2 s; a sensor streaming across a server restart sends
# its first DATA (one frame per 250 ms) before that HELLO. This covers one lost
# HELLO.
_MAX_HELD_CHUNKS_PER_SENSOR = 20
# How often the worker saves a recording checkpoint (raw files synced to disk, run
# start and clock proof): a run cut off before Stop loses at most this.
_CHECKPOINT_INTERVAL_S = 5.0


@dataclass(frozen=True, slots=True)
class RawCaptureFinalizeResult:
    status: RawCaptureFinalizeStatus
    manifest: RawCaptureManifest | None = None
    error: str | None = None
    queue_depth: int | None = None

    @property
    def completed(self) -> bool:
        return self.status == "completed"


@dataclass(slots=True, eq=False)
class _RunCapture:
    """One run's raw capture: what was stored, held back and lost."""

    run_id: str
    start_monotonic_us: int | None
    open: bool = True
    """Until Stop; a chunk that arrives later is not part of the run."""
    samples_stored: int = 0
    next_checkpoint_mono_s: float = 0.0
    losses: dict[str, RawCaptureLossStats] = field(default_factory=dict)
    presync_chunks: Counter[str] = field(default_factory=Counter)
    held_chunks: dict[str, list[RawCaptureChunk]] = field(default_factory=dict)
    # Each sensor's clock proof as it stood when its latest chunk arrived. That
    # proof, not one taken at Stop, vouches for its chunks: a sensor that went
    # quiet (or was evicted) before Stop was synced while it streamed.
    clock_proofs: dict[str, RawCaptureSensorClockSync] = field(default_factory=dict)

    def count_loss(self, sensor_id: str, loss: RawCaptureLossStats) -> None:
        self.losses[sensor_id] = self.losses.get(sensor_id, RawCaptureLossStats()) + loss


@dataclass(slots=True, eq=False)
class _FinalizeRequest:
    run: _RunCapture
    clock_proofs: Mapping[str, RawCaptureSensorClockSync] | None
    done: threading.Event = field(default_factory=threading.Event)
    result: RawCaptureFinalizeResult | None = None
    # Set by finalize_run when it gave up waiting; the worker then reports the
    # result late. ``lock`` makes "done" and "timed out" exclusive, so exactly one
    # of finalize_run's return and the late callback carries the result.
    timed_out: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)


class RunRawCaptureWriter:
    """Capture raw UDP chunks for the active run without blocking ingress.

    Ingest queues chunks and the worker thread stores them. Stop queues a finalize
    request behind the run's chunks, so the worker closes the run after its last
    one. Without a *history_db* (a write-disabled one) there is no worker and nothing
    is captured.
    """

    def __init__(
        self,
        *,
        history_db: HistoryDB | None,
        ingest_diagnostics: IngestDiagnosticsCollector | None = None,
        clock_proof: Callable[[str], RawCaptureSensorClockSync] | None = None,
        late_finalize_callback: Callable[[str, RawCaptureFinalizeResult], None] | None = None,
    ) -> None:
        self._ingest_diagnostics = ingest_diagnostics
        self._clock_proof = clock_proof
        self._late_finalize_callback = late_finalize_callback
        # Guards the run's capture state, and the order in which chunks and the
        # finalize request that ends their run are queued.
        self._lock = threading.RLock()
        # Chunks with their run, finalize requests, and None to end the worker.
        self._queue: queue.Queue[tuple[_RunCapture, RawCaptureChunk] | _FinalizeRequest | None] = (
            queue.Queue()
        )
        # The run being captured, else the last one until the next starts.
        self._run: _RunCapture | None = None
        self._thread: threading.Thread | None = None
        if history_db is not None:
            self._thread = threading.Thread(
                target=self._worker_loop, args=(history_db,), name="raw-capture-writer", daemon=True
            )
            self._thread.start()

    def start_run(self, run_id: str, *, run_start_monotonic_us: int | None = None) -> None:
        if self._thread is not None:
            with self._lock:
                self._run = _RunCapture(run_id, run_start_monotonic_us)

    @property
    def written_sample_count(self) -> int:
        """Raw samples stored so far for the current (else the last) run, all sensors.

        The same count History shows as the run's raw samples once the run is
        finalized (``RawCaptureManifest.total_samples``).
        """
        run = self._run
        return run.samples_stored if run is not None else 0

    def _open_run(self) -> _RunCapture | None:
        run = self._run
        return run if run is not None and run.open else None

    def capture_raw_samples(
        self,
        *,
        sensor_id: str,
        sample_rate_hz: int | None,
        t0_us: int,
        samples: np.ndarray,
    ) -> None:
        """Queue one chunk of the active run; never waits for the disk."""
        if self._open_run() is None:
            return
        samples_i16 = np.ascontiguousarray(samples, dtype=np.int16)
        chunk = RawCaptureChunk(
            sensor_id=sensor_id,
            sample_rate_hz=sample_rate_hz or 0,
            t0_us=t0_us,
            sample_count=samples_i16.shape[0],
            samples_i16le=samples_i16.tobytes(),
        )
        # Queued under the lock finalize_run takes to end the run, so a chunk is
        # either queued ahead of the run's finalize request or dropped with its
        # run: queued behind it, it would reopen the finished run's files.
        with self._lock:
            run = self._open_run()
            if run is None:
                return
            if self._clock_proof is not None:
                run.clock_proofs[sensor_id] = self._clock_proof(sensor_id)
            if not sample_rate_hz:
                # Synced but not yet announced: its HELLO, which carries the rate,
                # is still to come. The chunk is written with the rate that brings.
                held = run.held_chunks.setdefault(sensor_id, [])
                if len(held) < _MAX_HELD_CHUNKS_PER_SENSOR:
                    held.append(chunk)
                else:
                    run.count_loss(sensor_id, RawCaptureLossStats(invalid_chunk_count=1))
                return
            for held_chunk in run.held_chunks.pop(sensor_id, ()):
                self._queue_chunk(run, replace(held_chunk, sample_rate_hz=sample_rate_hz))
            self._queue_chunk(run, chunk)

    def _queue_chunk(self, run: _RunCapture, chunk: RawCaptureChunk) -> None:
        if self._queue.qsize() < _MAX_QUEUED_CHUNKS:
            self._queue.put_nowait((run, chunk))
            self._note_queue_depth()
            return
        run.count_loss(chunk.sensor_id, RawCaptureLossStats(queue_overflow_chunk_count=1))
        if self._ingest_diagnostics is not None:
            self._ingest_diagnostics.note_raw_capture_drop(depth=self._queue.qsize())
        LOGGER.error(
            "Raw capture queue full for run %s; dropping raw chunk for %s",
            run.run_id,
            chunk.sensor_id,
        )

    def _note_queue_depth(self) -> None:
        if self._ingest_diagnostics is not None:
            self._ingest_diagnostics.note_raw_capture_queue_depth(self._queue.qsize())

    def note_presync_chunk(self, *, sensor_id: str) -> None:
        """Count a chunk skipped because its sensor's clock was not synced yet."""
        run = self._open_run()
        if run is not None:
            run.presync_chunks[sensor_id] += 1

    def note_late_packet_loss(self, *, sensor_id: str) -> None:
        with self._lock:
            run = self._open_run()
            if run is not None:
                run.count_loss(sensor_id, RawCaptureLossStats(late_packet_chunk_count=1))

    def finalize_run(
        self,
        *,
        sensor_losses: Mapping[str, RawCaptureLossStats] | None = None,
        timeout_s: float = _FINALIZE_WAIT_TIMEOUT_S,
    ) -> RawCaptureFinalizeResult:
        """End the active run and store its manifest, with the *sensor_losses* added.

        Waits at most *timeout_s* for the disk; a ``timeout`` result is followed by
        the real one through the late-finalize callback.
        """
        with self._lock:
            run = self._open_run()
            if run is None:
                return RawCaptureFinalizeResult(status="not_configured")
            run.open = False
            for sensor_id, held in run.held_chunks.items():
                run.count_loss(sensor_id, RawCaptureLossStats(invalid_chunk_count=len(held)))
                LOGGER.warning(
                    "Raw capture for run %s dropped %d chunk(s) from %s: it never "
                    "announced its sample rate",
                    run.run_id,
                    len(held),
                    sensor_id,
                )
            clock_proofs = self._clock_proofs(run)
            for sensor_id, loss in (sensor_losses or {}).items():
                run.count_loss(sensor_id, loss)
            request = _FinalizeRequest(run, clock_proofs)
            self._queue.put(request)
        for sensor_id, chunk_count in sorted(run.presync_chunks.items()):
            LOGGER.info(
                "Raw capture for run %s skipped %d chunk(s) from %s sent before its "
                "clock sync; its capture starts at the first synced chunk",
                run.run_id,
                chunk_count,
                sensor_id,
            )
        self._note_queue_depth()
        request.done.wait(timeout_s)
        with request.lock:
            # The worker may have finished since the wait gave up: its result is
            # then this call's, not a late one.
            if request.result is not None:
                return request.result
            request.timed_out = True
        queue_depth = self._queue.qsize()
        LOGGER.error(
            "Timed out waiting %.2fs for raw capture finalize for run %s; queue depth=%s",
            timeout_s,
            run.run_id,
            queue_depth,
        )
        return RawCaptureFinalizeResult(
            status="timeout",
            error=f"raw capture finalize timed out for {run.run_id}",
            queue_depth=queue_depth,
        )

    def shutdown(self, timeout_s: float = 5.0) -> bool:
        """Store what is queued, then end the worker; whether it ended within *timeout_s*."""
        thread = self._thread
        if thread is None:
            return True
        self._queue.put(None)
        thread.join(timeout=timeout_s)
        if thread.is_alive():
            LOGGER.error(
                "Raw capture worker did not exit within %.2fs during shutdown; queue depth=%s",
                timeout_s,
                self._queue.qsize(),
            )
            return False
        self._thread = None
        return True

    # -- worker thread -------------------------------------------------------

    def _worker_loop(self, history_db: HistoryDB) -> None:
        while (item := self._queue.get()) is not None:
            self._note_queue_depth()
            if isinstance(item, _FinalizeRequest):
                self._finalize(history_db, item)
            else:
                self._store_chunk(history_db, *item)

    def _store_chunk(self, history_db: HistoryDB, run: _RunCapture, chunk: RawCaptureChunk) -> None:
        try:
            history_db.append_raw_capture_chunk(run.run_id, chunk)
        except Exception:
            with self._lock:
                run.count_loss(chunk.sensor_id, RawCaptureLossStats(write_error_chunk_count=1))
            if self._ingest_diagnostics is not None:
                self._ingest_diagnostics.note_raw_capture_write_error()
            LOGGER.exception(
                "Failed to persist raw capture chunk for run %s sensor %s",
                run.run_id,
                chunk.sensor_id,
            )
            return
        run.samples_stored += chunk.sample_count
        self._checkpoint_when_due(history_db, run)

    def _checkpoint_when_due(self, history_db: HistoryDB, run: _RunCapture) -> None:
        """Save the open run's recording checkpoint every ``_CHECKPOINT_INTERVAL_S``."""
        now = time.monotonic()
        with self._lock:
            if not run.open or now < run.next_checkpoint_mono_s:
                return
            run.next_checkpoint_mono_s = now + _CHECKPOINT_INTERVAL_S
            clock_proofs = self._clock_proofs(run)
        try:
            history_db.checkpoint_raw_capture(
                run.run_id,
                run_start_monotonic_us=run.start_monotonic_us,
                sensor_clock_sync=clock_proofs,
            )
        except (OSError, ValueError):
            LOGGER.warning(
                "Failed to save the raw capture checkpoint for run %s", run.run_id, exc_info=True
            )

    def _clock_proofs(self, run: _RunCapture) -> dict[str, RawCaptureSensorClockSync] | None:
        """Each sensor's proof at its latest chunk; one taken now if it only had losses."""
        if self._clock_proof is None:
            return None
        return {
            sensor_id: run.clock_proofs.get(sensor_id) or self._clock_proof(sensor_id)
            for sensor_id in sorted(run.clock_proofs.keys() | run.losses.keys())
        } or None

    def _finalize(self, history_db: HistoryDB, request: _FinalizeRequest) -> None:
        run = request.run
        try:
            result = RawCaptureFinalizeResult(
                status="completed",
                manifest=history_db.finalize_raw_capture(
                    run.run_id,
                    run_start_monotonic_us=run.start_monotonic_us,
                    sensor_clock_sync=request.clock_proofs,
                    sensor_losses=dict(sorted(run.losses.items())) or None,
                ),
                queue_depth=self._queue.qsize(),
            )
        except Exception as exc:
            LOGGER.exception("Failed to finalize raw capture for run %s", run.run_id)
            result = RawCaptureFinalizeResult(
                status="failed",
                error=f"raw capture finalize failed for {run.run_id}: {exc}",
                queue_depth=self._queue.qsize(),
            )
        with request.lock:
            request.result = result
            report_late = request.timed_out
        request.done.set()
        if report_late and self._late_finalize_callback is not None:
            try:
                self._late_finalize_callback(run.run_id, result)
            except Exception:
                LOGGER.exception("Late raw capture finalize callback failed for run %s", run.run_id)
