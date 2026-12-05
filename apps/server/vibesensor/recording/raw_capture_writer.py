"""Recorder-owned raw waveform sideband capture writer."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
from vibesensor.recording.raw_capture import (
    RawCaptureChunk,
    RawCaptureLossStats,
    RawCaptureManifest,
    RawCaptureSensorClockSync,
)
from vibesensor.recording.run_schema import RawCaptureFinalizeStatus

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB

__all__ = ["RawCaptureFinalizeResult", "RunRawCaptureWriter"]

_QUEUE_MAXSIZE = 2048
_FINALIZE_WAIT_TIMEOUT_S = 5.0
_CONTROL_REQUEST_ENQUEUE_TIMEOUT_S = 1.0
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


@dataclass(slots=True)
class _FinalizeRequest:
    run_id: str
    run_start_monotonic_us: int | None = None
    sensor_clock_sync: Mapping[str, RawCaptureSensorClockSync] | None = None
    sensor_losses: _RunCaptureStats | None = None
    extra_sensor_losses: Mapping[str, RawCaptureLossStats] | None = None
    done: threading.Event = field(default_factory=threading.Event)
    manifest: RawCaptureManifest | None = None
    error: BaseException | None = None
    # Set by finalize_run when it gave up waiting; the worker then reports the
    # result late. ``lock`` makes "done" and "timed out" exclusive, so exactly one
    # of finalize_run's return and the late callback carries the result.
    timed_out: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass(slots=True)
class _ShutdownRequest:
    done: threading.Event = field(default_factory=threading.Event)


@dataclass(slots=True)
class _MutableLossStats:
    late_packet_chunk_count: int = 0
    queue_overflow_chunk_count: int = 0
    invalid_chunk_count: int = 0
    write_error_chunk_count: int = 0

    def freeze(self) -> RawCaptureLossStats:
        return RawCaptureLossStats(
            late_packet_chunk_count=self.late_packet_chunk_count,
            queue_overflow_chunk_count=self.queue_overflow_chunk_count,
            invalid_chunk_count=self.invalid_chunk_count,
            write_error_chunk_count=self.write_error_chunk_count,
        )


@dataclass(frozen=True, slots=True)
class _HeldChunk:
    t0_us: int
    sample_count: int
    samples_i16le: bytes


@dataclass(slots=True)
class _RunCaptureStats:
    by_sensor: dict[str, _MutableLossStats] = field(default_factory=dict)
    seen_sensor_ids: set[str] = field(default_factory=set)
    presync_chunks_by_sensor: dict[str, int] = field(default_factory=dict)
    held_by_sensor: dict[str, list[_HeldChunk]] = field(default_factory=dict)
    # Each sensor's clock proof as it stood when its latest chunk arrived. That
    # proof, not one taken at Stop, vouches for its chunks: a sensor that went
    # quiet (or was evicted) before Stop was synced while it streamed.
    last_chunk_clock_sync: dict[str, RawCaptureSensorClockSync] = field(default_factory=dict)

    def _sensor(self, sensor_id: str) -> _MutableLossStats:
        return self.by_sensor.setdefault(sensor_id, _MutableLossStats())

    def record_queue_overflow(self, sensor_id: str) -> None:
        self.seen_sensor_ids.add(sensor_id)
        self._sensor(sensor_id).queue_overflow_chunk_count += 1

    def record_late_packet(self, sensor_id: str) -> None:
        self.seen_sensor_ids.add(sensor_id)
        self._sensor(sensor_id).late_packet_chunk_count += 1

    def record_invalid_chunk(self, sensor_id: str) -> None:
        self.seen_sensor_ids.add(sensor_id)
        self._sensor(sensor_id).invalid_chunk_count += 1

    def record_write_error(self, sensor_id: str) -> None:
        self.seen_sensor_ids.add(sensor_id)
        self._sensor(sensor_id).write_error_chunk_count += 1

    def record_seen(self, sensor_id: str) -> None:
        self.seen_sensor_ids.add(sensor_id)

    def record_presync_chunk(self, sensor_id: str) -> None:
        self.presync_chunks_by_sensor[sensor_id] = (
            self.presync_chunks_by_sensor.get(sensor_id, 0) + 1
        )

    def hold_chunk(self, sensor_id: str, chunk: _HeldChunk) -> bool:
        """Keep a chunk until its sensor's rate is known; False when its hold is full."""
        held = self.held_by_sensor.setdefault(sensor_id, [])
        if len(held) >= _MAX_HELD_CHUNKS_PER_SENSOR:
            return False
        self.seen_sensor_ids.add(sensor_id)
        held.append(chunk)
        return True

    def take_held_chunks(self, sensor_id: str) -> list[_HeldChunk]:
        return self.held_by_sensor.pop(sensor_id, [])

    def drop_held_chunks(self) -> dict[str, int]:
        """Count the chunks whose sensor never sent its rate as invalid."""
        dropped = {sensor_id: len(held) for sensor_id, held in self.held_by_sensor.items()}
        self.held_by_sensor.clear()
        for sensor_id, count in dropped.items():
            self._sensor(sensor_id).invalid_chunk_count += count
        return dropped

    def freeze(self) -> dict[str, RawCaptureLossStats]:
        frozen: dict[str, RawCaptureLossStats] = {}
        for sensor_id, stats in self.by_sensor.items():
            loss_stats = stats.freeze()
            if loss_stats.total_loss_event_count <= 0:
                continue
            frozen[sensor_id] = loss_stats
        return frozen


class RunRawCaptureWriter:
    """Capture raw UDP chunks for the active run without blocking ingress."""

    __slots__ = (
        "_active_run_id",
        "_counted_run_id",
        "_deferred_finalizes",
        "_history_db",
        "_ingest_diagnostics",
        "_last_checkpoint_mono_s",
        "_late_finalize_callback",
        "_lock",
        "_logger",
        "_queue",
        "_run_stats",
        "_sensor_sync_snapshotter",
        "_written_sample_count",
        "_thread",
        "_run_start_monotonic_us",
    )

    def __init__(
        self,
        *,
        history_db: HistoryDB | None,
        logger: logging.Logger,
        ingest_diagnostics: IngestDiagnosticsCollector | None = None,
        sensor_sync_snapshotter: (
            Callable[[tuple[str, ...]], Mapping[str, RawCaptureSensorClockSync] | None] | None
        ) = None,
        late_finalize_callback: Callable[[str, RawCaptureFinalizeResult], None] | None = None,
    ) -> None:
        self._history_db = history_db
        self._logger = logger
        self._ingest_diagnostics = ingest_diagnostics
        self._late_finalize_callback = late_finalize_callback
        self._lock = threading.RLock()
        self._sensor_sync_snapshotter = sensor_sync_snapshotter
        self._queue: queue.Queue[
            tuple[str, RawCaptureChunk, _RunCaptureStats | None]
            | _FinalizeRequest
            | _ShutdownRequest
        ] = queue.Queue(maxsize=_QUEUE_MAXSIZE)
        self._active_run_id: str | None = None
        self._run_start_monotonic_us: int | None = None
        self._run_stats: _RunCaptureStats | None = None
        # The run whose stored raw samples are counted: the active one, else the
        # last one until the next starts (as the recorder's status describes it).
        self._counted_run_id: str | None = None
        self._written_sample_count = 0
        self._last_checkpoint_mono_s: float | None = None
        # Finalize requests that found the queue full; each is queued as soon as
        # there is room, or run by the worker when it shuts down first.
        self._deferred_finalizes: list[_FinalizeRequest] = []
        self._thread: threading.Thread | None = None
        if self._history_db is not None:
            self._thread = threading.Thread(
                target=self._worker_loop,
                name="raw-capture-writer",
                daemon=True,
            )
            self._thread.start()

    def start_run(self, run_id: str, *, run_start_monotonic_us: int | None = None) -> None:
        with self._lock:
            self._active_run_id = run_id
            self._run_start_monotonic_us = run_start_monotonic_us
            self._run_stats = _RunCaptureStats()
            self._counted_run_id = run_id
            self._written_sample_count = 0

    @property
    def written_sample_count(self) -> int:
        """Raw samples stored so far for the current (else the last) run, all sensors.

        The same count History shows as the run's raw samples once the run is
        finalized (``RawCaptureManifest.total_samples``).
        """
        with self._lock:
            return self._written_sample_count

    def capture_raw_samples(
        self,
        *,
        sensor_id: str,
        sample_rate_hz: int | None,
        t0_us: int,
        samples: np.ndarray,
    ) -> None:
        history_db = self._history_db
        if history_db is None:
            return
        with self._lock:
            run_id = self._active_run_id
            run_stats = self._run_stats
        if run_id is None:
            return
        samples_i16 = np.ascontiguousarray(samples, dtype=np.int16)
        if samples_i16.ndim != 2 or samples_i16.shape[1] != 3 or samples_i16.shape[0] <= 0:
            if run_stats is not None:
                run_stats.record_invalid_chunk(sensor_id)
            return
        chunk = _HeldChunk(
            t0_us=int(t0_us),
            sample_count=int(samples_i16.shape[0]),
            samples_i16le=samples_i16.tobytes(order="C"),
        )
        chunk_clock_sync = None
        if self._sensor_sync_snapshotter is not None:
            # The proof at arrival is the one that vouches for this chunk.
            chunk_clock_sync = (self._sensor_sync_snapshotter((sensor_id,)) or {}).get(sensor_id)
        normalized_rate = int(sample_rate_hz or 0)
        if normalized_rate <= 0:
            # Synced but not yet announced: its HELLO, which carries the rate,
            # is still to come. Write the chunk with the rate that HELLO brings.
            if run_stats is None:
                return
            # The lock keeps finalize from settling the held chunks meanwhile.
            with self._lock:
                held = self._run_stats is run_stats and run_stats.hold_chunk(sensor_id, chunk)
                if held and chunk_clock_sync is not None:
                    run_stats.last_chunk_clock_sync[sensor_id] = chunk_clock_sync
            if not held:
                run_stats.record_invalid_chunk(sensor_id)
            return
        # Queue under the lock finalize_run takes to end the run, so a chunk is
        # either queued ahead of the run's finalize request or dropped with its
        # run: queued behind it, it would reopen the finished run's files.
        # put_nowait never blocks, so ingest does not wait on the worker.
        with self._lock:
            if self._active_run_id != run_id:
                return
            if run_stats is not None:
                run_stats.record_seen(sensor_id)
                if chunk_clock_sync is not None:
                    run_stats.last_chunk_clock_sync[sensor_id] = chunk_clock_sync
                for held_chunk in run_stats.take_held_chunks(sensor_id):
                    self._enqueue_chunk(run_id, run_stats, sensor_id, normalized_rate, held_chunk)
            self._enqueue_chunk(run_id, run_stats, sensor_id, normalized_rate, chunk)

    def _enqueue_chunk(
        self,
        run_id: str,
        run_stats: _RunCaptureStats | None,
        sensor_id: str,
        sample_rate_hz: int,
        chunk: _HeldChunk,
    ) -> None:
        try:
            self._queue.put_nowait(
                (
                    run_id,
                    RawCaptureChunk(
                        sensor_id=sensor_id,
                        sample_rate_hz=sample_rate_hz,
                        t0_us=chunk.t0_us,
                        sample_count=chunk.sample_count,
                        samples_i16le=chunk.samples_i16le,
                    ),
                    run_stats,
                )
            )
            if self._ingest_diagnostics is not None:
                self._ingest_diagnostics.note_raw_capture_queue_depth(self._queue.qsize())
        except queue.Full:
            if run_stats is not None:
                run_stats.record_queue_overflow(sensor_id)
            if self._ingest_diagnostics is not None:
                self._ingest_diagnostics.note_raw_capture_drop(depth=self._queue.qsize())
            self._logger.error(
                "Raw capture queue full for run %s; dropping raw chunk for %s",
                run_id,
                sensor_id,
            )

    def finalize_run(
        self,
        run_id: str,
        *,
        sensor_losses: Mapping[str, RawCaptureLossStats] | None = None,
        timeout_s: float = _FINALIZE_WAIT_TIMEOUT_S,
    ) -> RawCaptureFinalizeResult:
        if self._history_db is None or self._thread is None:
            return RawCaptureFinalizeResult(status="not_configured")
        with self._lock:
            if self._active_run_id == run_id:
                self._active_run_id = None
            run_start_monotonic_us = self._run_start_monotonic_us
            self._run_start_monotonic_us = None
            run_stats = self._run_stats
            self._run_stats = None
            unannounced = run_stats.drop_held_chunks() if run_stats is not None else {}
        if run_stats is not None:
            for sensor_id, chunk_count in sorted(unannounced.items()):
                self._logger.warning(
                    "Raw capture for run %s dropped %d chunk(s) from %s: it never "
                    "announced its sample rate",
                    run_id,
                    chunk_count,
                    sensor_id,
                )
            for sensor_id, chunk_count in sorted(run_stats.presync_chunks_by_sensor.items()):
                self._logger.info(
                    "Raw capture for run %s skipped %d chunk(s) from %s sent before its "
                    "clock sync; its capture starts at the first synced chunk",
                    run_id,
                    chunk_count,
                    sensor_id,
                )
        sensor_clock_sync = (
            self._sensor_clock_sync(
                run_stats.seen_sensor_ids, dict(run_stats.last_chunk_clock_sync)
            )
            if run_stats is not None
            else None
        )
        request = _FinalizeRequest(
            run_id=run_id,
            run_start_monotonic_us=run_start_monotonic_us,
            sensor_clock_sync=sensor_clock_sync,
            sensor_losses=run_stats,
            extra_sensor_losses=sensor_losses,
        )
        try:
            self._queue.put(
                request,
                timeout=_bounded_wait_timeout(_CONTROL_REQUEST_ENQUEUE_TIMEOUT_S),
            )
        except queue.Full:
            queue_depth = self._queue.qsize()
            self._logger.error(
                "Timed out queueing raw capture finalize for run %s; queue depth=%s. "
                "It is queued once there is room and its result is reported late.",
                run_id,
                queue_depth,
            )
            # Stop does not wait for the disk: the run's chunks still in the queue
            # are written, then this request closes the files and stores the
            # manifest, and the late-finalize callback reports it.
            request.timed_out = True
            with self._lock:
                self._deferred_finalizes.append(request)
            threading.Thread(
                target=self._queue_when_room,
                args=(request,),
                name="raw-capture-finalize-requeue",
                daemon=True,
            ).start()
            return RawCaptureFinalizeResult(
                status="enqueue_timeout",
                error=f"raw capture finalize enqueue timed out for {run_id}",
                queue_depth=queue_depth,
            )
        if self._ingest_diagnostics is not None:
            self._ingest_diagnostics.note_raw_capture_queue_depth(self._queue.qsize())
        finished = request.done.wait(timeout=_bounded_wait_timeout(timeout_s))
        if not finished:
            with request.lock:
                # The worker may have finished since the wait gave up: its
                # result is then this call's, not a late one.
                finished = request.done.is_set()
                request.timed_out = not finished
        if not finished:
            queue_depth = self._queue.qsize()
            self._logger.error(
                "Timed out waiting %.2fs for raw capture finalize for run %s; queue depth=%s",
                max(0.0, float(timeout_s)),
                run_id,
                queue_depth,
            )
            return RawCaptureFinalizeResult(
                status="timeout",
                error=f"raw capture finalize timed out for {run_id}",
                queue_depth=queue_depth,
            )
        if request.error is not None:
            return RawCaptureFinalizeResult(
                status="failed",
                error=f"raw capture finalize failed for {run_id}: {request.error}",
                queue_depth=self._queue.qsize(),
            )
        return RawCaptureFinalizeResult(
            status="completed",
            manifest=request.manifest,
            queue_depth=self._queue.qsize(),
        )

    def note_presync_chunk(self, *, sensor_id: str) -> None:
        """Count a chunk skipped because its sensor's clock was not synced yet."""
        with self._lock:
            run_stats = self._run_stats
            run_id = self._active_run_id
        if run_id is None or run_stats is None:
            return
        run_stats.record_presync_chunk(sensor_id)

    def note_late_packet_loss(self, *, sensor_id: str) -> None:
        with self._lock:
            run_stats = self._run_stats
            run_id = self._active_run_id
        if run_id is None or run_stats is None:
            return
        run_stats.record_late_packet(sensor_id)

    def shutdown(self, timeout_s: float = 5.0) -> bool:
        """Drain queued chunks, then stop the worker within one ``timeout_s`` budget.

        Returns ``True`` only when the worker consumed the shutdown request and
        exited. The enqueue wait and the drain/exit wait share one deadline, and
        the result is read after the join so a worker that finishes during the
        join is reported as a clean shutdown.
        """
        thread = self._thread
        if thread is None:
            return True
        deadline = time.monotonic() + _bounded_wait_timeout(timeout_s)
        request = _ShutdownRequest()
        try:
            self._queue.put(
                request,
                timeout=_bounded_wait_timeout(min(timeout_s, _CONTROL_REQUEST_ENQUEUE_TIMEOUT_S)),
            )
        except queue.Full:
            self._logger.error(
                "Timed out queueing raw capture shutdown; queue depth=%s",
                self._queue.qsize(),
            )
            return False
        if self._ingest_diagnostics is not None:
            self._ingest_diagnostics.note_raw_capture_queue_depth(self._queue.qsize())
        thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if not thread.is_alive():
            self._thread = None
            return request.done.is_set()
        self._logger.error(
            "Raw capture worker did not exit within %.2fs during shutdown",
            max(0.0, float(timeout_s)),
        )
        return False

    def _queue_when_room(self, request: _FinalizeRequest) -> None:
        """Queue a finalize that found the queue full, behind the run's own chunks."""
        self._queue.put(request)

    def _worker_loop(self) -> None:
        history_db = self._history_db
        assert history_db is not None
        while True:
            item = self._queue.get()
            try:
                if self._ingest_diagnostics is not None:
                    self._ingest_diagnostics.note_raw_capture_queue_depth(self._queue.qsize())
                if isinstance(item, _ShutdownRequest):
                    # Every chunk queued before the shutdown is written: a finalize
                    # still waiting for room can close its run now.
                    with self._lock:
                        deferred, self._deferred_finalizes = self._deferred_finalizes, []
                    for request in deferred:
                        self._finalize(history_db, request)
                    item.done.set()
                    return
                if isinstance(item, _FinalizeRequest):
                    with self._lock:
                        if item in self._deferred_finalizes:
                            self._deferred_finalizes.remove(item)
                    if not item.done.is_set():
                        self._finalize(history_db, item)
                    continue
                run_id, chunk, run_stats = item
                try:
                    history_db.append_raw_capture_chunk(run_id, chunk)
                except BaseException:  # noqa: BLE001
                    if run_stats is not None:
                        run_stats.record_write_error(chunk.sensor_id)
                    if self._ingest_diagnostics is not None:
                        self._ingest_diagnostics.note_raw_capture_write_error()
                    self._logger.error(
                        "Failed to persist raw capture chunk for run %s sensor %s",
                        run_id,
                        chunk.sensor_id,
                        exc_info=True,
                    )
                    continue
                with self._lock:
                    if run_id == self._counted_run_id:
                        self._written_sample_count += chunk.sample_count
                self._checkpoint_when_due(history_db, run_id, run_stats)
            finally:
                self._queue.task_done()

    def _finalize(self, history_db: HistoryDB, request: _FinalizeRequest) -> None:
        try:
            request.manifest = history_db.finalize_raw_capture(
                request.run_id,
                run_start_monotonic_us=request.run_start_monotonic_us,
                sensor_clock_sync=request.sensor_clock_sync,
                sensor_losses=_merge_sensor_losses(
                    request.sensor_losses.freeze() if request.sensor_losses is not None else None,
                    request.extra_sensor_losses,
                ),
            )
        except BaseException as exc:  # noqa: BLE001
            request.error = exc
            self._logger.error(
                "Failed to finalize raw capture for run %s",
                request.run_id,
                exc_info=True,
            )
        finally:
            with request.lock:
                request.done.set()
                report_late = request.timed_out
            if report_late:
                self._notify_late_finalize(request)

    def _checkpoint_when_due(
        self,
        history_db: HistoryDB,
        run_id: str,
        run_stats: _RunCaptureStats | None,
    ) -> None:
        """Save the active run's recording checkpoint every ``_CHECKPOINT_INTERVAL_S``."""
        now = time.monotonic()
        last = self._last_checkpoint_mono_s
        if last is not None and now - last < _CHECKPOINT_INTERVAL_S:
            return
        self._last_checkpoint_mono_s = now
        with self._lock:
            if self._active_run_id != run_id:
                return
            run_start_monotonic_us = self._run_start_monotonic_us
        sensor_clock_sync = None
        if run_stats is not None:
            with self._lock:
                seen_sensor_ids = run_stats.seen_sensor_ids.copy()
                last_chunk_clock_sync = dict(run_stats.last_chunk_clock_sync)
            sensor_clock_sync = self._sensor_clock_sync(seen_sensor_ids, last_chunk_clock_sync)
        try:
            history_db.checkpoint_raw_capture(
                run_id,
                run_start_monotonic_us=run_start_monotonic_us,
                sensor_clock_sync=sensor_clock_sync,
            )
        except (OSError, ValueError):
            self._logger.warning(
                "Failed to save the raw capture checkpoint for run %s", run_id, exc_info=True
            )

    def _sensor_clock_sync(
        self,
        seen_sensor_ids: set[str],
        last_chunk_clock_sync: dict[str, RawCaptureSensorClockSync],
    ) -> dict[str, RawCaptureSensorClockSync] | None:
        """Each seen sensor's proof at its latest chunk; taken now for any without one."""
        if self._sensor_sync_snapshotter is None or not seen_sensor_ids:
            return None
        unproven = tuple(sorted(seen_sensor_ids - last_chunk_clock_sync.keys()))
        proofs = dict((self._sensor_sync_snapshotter(unproven) or {}) if unproven else {})
        proofs.update(last_chunk_clock_sync)
        return {sensor_id: proofs[sensor_id] for sensor_id in sorted(proofs)}

    def _notify_late_finalize(self, request: _FinalizeRequest) -> None:
        callback = self._late_finalize_callback
        if callback is None:
            return
        if request.error is not None:
            result = RawCaptureFinalizeResult(
                status="failed",
                error=f"raw capture finalize failed for {request.run_id}: {request.error}",
                queue_depth=self._queue.qsize(),
            )
        else:
            result = RawCaptureFinalizeResult(
                status="completed",
                manifest=request.manifest,
                queue_depth=self._queue.qsize(),
            )
        try:
            callback(request.run_id, result)
        except BaseException:  # noqa: BLE001
            self._logger.exception(
                "Late raw capture finalize callback failed for run %s",
                request.run_id,
            )


def _merge_sensor_losses(
    primary: Mapping[str, RawCaptureLossStats] | None,
    secondary: Mapping[str, RawCaptureLossStats] | None,
) -> dict[str, RawCaptureLossStats] | None:
    if not primary and not secondary:
        return None
    merged: dict[str, RawCaptureLossStats] = {}
    sensor_ids = set(primary or ()) | set(secondary or ())
    for sensor_id in sorted(sensor_ids):
        losses = RawCaptureLossStats()
        if primary is not None:
            losses = losses.merged(primary.get(sensor_id, RawCaptureLossStats()))
        if secondary is not None:
            losses = losses.merged(secondary.get(sensor_id, RawCaptureLossStats()))
        if losses.total_loss_event_count <= 0:
            continue
        merged[sensor_id] = losses
    return merged or None


def _bounded_wait_timeout(timeout_s: float) -> float:
    return max(0.1, float(timeout_s))
