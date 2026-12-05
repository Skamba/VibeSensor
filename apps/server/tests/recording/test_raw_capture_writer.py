from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from test_support.clock_sync import complete_clock_sync
from test_support.history_db_lifecycle import create_recording_run

from vibesensor.history.history_db import HistoryDB
from vibesensor.history.raw_capture_store import RAW_CAPTURE_DIR_NAME
from vibesensor.ingest.protocol_messages import HelloMessage
from vibesensor.ingest.protocol_packing import pack_data
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.ingest.udp_data_rx import DataDatagramProtocol
from vibesensor.recording.raw_capture import (
    RawCaptureChunk,
    RawCaptureLossStats,
    RawCaptureManifest,
    RawCaptureSensorClockSync,
    RawCaptureSensorLossStats,
    RawCaptureSensorManifest,
)
from vibesensor.recording.raw_capture_writer import RunRawCaptureWriter

_QUEUE_OVERFILL_CHUNK_COUNT = 2_100


def _samples() -> np.ndarray:
    return np.asarray([[1, 2, 3], [4, 5, 6]], dtype=np.int16)


def _overfill_capture_queue(
    writer: RunRawCaptureWriter,
    *,
    sensor_id: str,
    start_t0_us: int,
    count: int = _QUEUE_OVERFILL_CHUNK_COUNT,
) -> None:
    for index in range(count):
        writer.capture_raw_samples(
            sensor_id=sensor_id,
            sample_rate_hz=800,
            t0_us=start_t0_us + index,
            samples=_samples(),
        )


class _FirstAppendBlocksHistoryDb:
    """Park the writer worker on its first append until ``block_append`` is set."""

    def __init__(self) -> None:
        self.first_started = threading.Event()
        self.block_append = threading.Event()

    def append_raw_capture_chunk(self, _run_id: str, _chunk: RawCaptureChunk) -> None:
        if self.first_started.is_set():
            return
        self.first_started.set()
        self.block_append.wait()

    def checkpoint_raw_capture(self, _run_id: str, **_anchors: object) -> None:
        return None

    def finalize_raw_capture(
        self,
        _run_id: str,
        *,
        run_start_monotonic_us: int | None = None,
        sensor_clock_sync=None,
        sensor_losses=None,
    ) -> None:
        del run_start_monotonic_us, sensor_clock_sync, sensor_losses


def _merged_loss_stats(sensor_losses: dict[str, RawCaptureLossStats] | None) -> RawCaptureLossStats:
    merged = RawCaptureLossStats()
    for loss_stats in (sensor_losses or {}).values():
        merged = merged.merged(loss_stats)
    return merged


def _manifest_from_chunks(
    *,
    run_id: str,
    stored_chunks: dict[str, list[RawCaptureChunk]],
    run_start_monotonic_us: int | None,
    sensor_clock_sync: dict[str, RawCaptureSensorClockSync] | None,
    sensor_losses: dict[str, RawCaptureLossStats] | None,
) -> RawCaptureManifest:
    sensor_manifests: list[RawCaptureSensorManifest] = []
    total_samples = 0
    total_bytes = 0
    for sensor_id, chunks in sorted(stored_chunks.items()):
        sample_count = sum(chunk.sample_count for chunk in chunks)
        bytes_written = sum(len(chunk.samples_i16le) for chunk in chunks)
        total_samples += sample_count
        total_bytes += bytes_written
        sensor_manifests.append(
            RawCaptureSensorManifest(
                sensor_id=sensor_id,
                sample_rate_hz=chunks[0].sample_rate_hz,
                data_file=f"{sensor_id}.raw.i16le",
                index_file=f"{sensor_id}.index.jsonl",
                sample_count=sample_count,
                chunk_count=len(chunks),
                bytes_written=bytes_written,
                first_t0_us=chunks[0].t0_us,
                last_t0_us=chunks[-1].t0_us,
                clock_sync=(
                    sensor_clock_sync.get(sensor_id) if sensor_clock_sync is not None else None
                ),
                declared_sample_rate_hz=chunks[0].sample_rate_hz,
                sample_rate_proof_state="observed_consistent",
            )
        )
    return RawCaptureManifest(
        run_id=run_id,
        relative_dir=f"raw-runs/{run_id}",
        sensors=tuple(sensor_manifests),
        total_samples=total_samples,
        total_bytes=total_bytes,
        created_at="2025-01-01T00:00:00Z",
        run_start_monotonic_us=run_start_monotonic_us,
        sensor_losses=tuple(
            RawCaptureSensorLossStats(sensor_id=sensor_id, losses=loss_stats)
            for sensor_id, loss_stats in sorted((sensor_losses or {}).items())
            if loss_stats.total_loss_event_count > 0
        ),
        losses=_merged_loss_stats(sensor_losses),
    )


def test_raw_capture_writer_finalize_returns_manifest_with_persisted_loss_counts() -> None:
    expected_sync = {
        "sensor-a": RawCaptureSensorClockSync(
            clock_domain="server_monotonic",
            proof_state="verified",
        ),
        "sensor-b": RawCaptureSensorClockSync(
            clock_domain="unverified",
            proof_state="missing_sync",
        ),
        "sensor-c": RawCaptureSensorClockSync(
            clock_domain="unverified",
            proof_state="missing_sync",
        ),
    }

    class FakeHistoryDb:
        def __init__(self) -> None:
            self.first_started = threading.Event()
            self.allow_first_write = threading.Event()
            self.first_write_completed = threading.Event()
            self.stored_chunks: dict[str, list[RawCaptureChunk]] = {}

        def append_raw_capture_chunk(self, _run_id: str, chunk: RawCaptureChunk) -> None:
            if not self.first_started.is_set():
                self.first_started.set()
                self.allow_first_write.wait()
            if chunk.sensor_id == "sensor-b":
                raise OSError("simulated raw capture write failure")
            self.stored_chunks.setdefault(chunk.sensor_id, []).append(chunk)
            self.first_write_completed.set()

        def checkpoint_raw_capture(self, _run_id: str, **_anchors: object) -> None:
            return None

        def finalize_raw_capture(
            self,
            run_id: str,
            *,
            run_start_monotonic_us: int | None = None,
            sensor_clock_sync=None,
            sensor_losses=None,
        ):
            return _manifest_from_chunks(
                run_id=run_id,
                stored_chunks=self.stored_chunks,
                run_start_monotonic_us=run_start_monotonic_us,
                sensor_clock_sync=dict(sensor_clock_sync or {}),
                sensor_losses=dict(sensor_losses or {}),
            )

    history_db = FakeHistoryDb()
    writer = RunRawCaptureWriter(
        history_db=history_db,
        logger=logging.getLogger(__name__),
        sensor_sync_snapshotter=lambda sensor_ids: {
            sensor_id: expected_sync[sensor_id] for sensor_id in sensor_ids
        },
    )
    writer.start_run("run-losses", run_start_monotonic_us=1234)

    writer.capture_raw_samples(
        sensor_id="sensor-a",
        sample_rate_hz=800,
        t0_us=1000,
        samples=_samples(),
    )
    assert history_db.first_started.wait(timeout=2.0)

    writer.capture_raw_samples(
        sensor_id="sensor-b",
        sample_rate_hz=800,
        t0_us=1100,
        samples=_samples(),
    )
    writer.capture_raw_samples(
        sensor_id="sensor-c",
        sample_rate_hz=0,
        t0_us=1200,
        samples=_samples(),
    )
    writer.note_late_packet_loss(sensor_id="sensor-b")
    _overfill_capture_queue(writer, sensor_id="sensor-a", start_t0_us=2000)

    history_db.allow_first_write.set()
    assert history_db.first_write_completed.wait(timeout=2.0)
    result = writer.finalize_run(
        "run-losses",
        sensor_losses={"sensor-d": RawCaptureLossStats(udp_ingest_queue_drop_count=2)},
    )

    assert result.completed is True
    manifest = result.manifest
    assert manifest is not None
    assert manifest.run_start_monotonic_us == 1234
    assert manifest.total_samples > 0
    assert manifest.total_bytes > 0
    sensor_a_manifest = manifest.sensor_manifest("sensor-a")
    assert sensor_a_manifest is not None
    assert sensor_a_manifest.clock_sync == expected_sync["sensor-a"]
    sensor_a_loss = manifest.sensor_loss("sensor-a")
    assert sensor_a_loss is not None
    assert sensor_a_loss.losses.queue_overflow_chunk_count > 0
    sensor_b_loss = manifest.sensor_loss("sensor-b")
    assert sensor_b_loss is not None
    assert sensor_b_loss.losses.write_error_chunk_count == 1
    assert sensor_b_loss.losses.late_packet_chunk_count == 1
    sensor_c_loss = manifest.sensor_loss("sensor-c")
    assert sensor_c_loss is not None
    assert sensor_c_loss.losses.invalid_chunk_count == 1
    sensor_d_loss = manifest.sensor_loss("sensor-d")
    assert sensor_d_loss is not None
    assert sensor_d_loss.losses.udp_ingest_queue_drop_count == 2
    # Live counts only the samples stored, so it ends at History's raw-sample
    # total: the failed write and the invalid chunk are not in either. It
    # describes the stopped run until the next one starts.
    assert writer.written_sample_count == manifest.total_samples
    writer.start_run("run-next")
    assert writer.written_sample_count == 0

    assert writer.shutdown()


class _StoringHistoryDb:
    def __init__(self) -> None:
        self.stored_chunks: dict[str, list[RawCaptureChunk]] = {}

    def append_raw_capture_chunk(self, _run_id: str, chunk: RawCaptureChunk) -> None:
        self.stored_chunks.setdefault(chunk.sensor_id, []).append(chunk)

    def checkpoint_raw_capture(self, _run_id: str, **_anchors: object) -> None:
        return None

    def finalize_raw_capture(
        self,
        run_id: str,
        *,
        run_start_monotonic_us: int | None = None,
        sensor_clock_sync=None,
        sensor_losses=None,
    ) -> RawCaptureManifest:
        return _manifest_from_chunks(
            run_id=run_id,
            stored_chunks=self.stored_chunks,
            run_start_monotonic_us=run_start_monotonic_us,
            sensor_clock_sync=dict(sensor_clock_sync or {}),
            sensor_losses=dict(sensor_losses or {}),
        )


def test_a_run_keeps_the_chunks_a_sensor_streams_before_its_hello() -> None:
    """After a server restart a sensor keeps streaming and says HELLO, which carries
    its sample rate, only every 2 s. Its DATA syncs its clock before that HELLO
    (#4146); the chunks stamped in between are written once the rate is known,
    not dropped as invalid (Pi, 2026.10.4.41: 9 of 356 chunks, a degraded run)."""
    sensor_id = "aabbccddee41"
    frame_samples = 200
    history_db = _StoringHistoryDb()
    writer = RunRawCaptureWriter(history_db=history_db, logger=logging.getLogger(__name__))
    writer.start_run("run-restart")
    registry = SensorRegistry()
    data_rx = DataDatagramProtocol(
        registry=registry, processor=MagicMock(), raw_capture_sink=writer
    )
    addr = ("10.4.0.2", 50123)
    # The sensor ran on while the server restarted, so its clock is ahead of
    # the server's (server minus device time is negative), whatever the host's uptime.
    offset_us = -90_000_000
    # Synced frames are stamped on the server's monotonic clock, as the
    # registry sees it; the first frame is still on bare device time.
    server_base_us = int(time.monotonic() * 1_000_000)
    seq = 0

    def stream(count: int, *, synced: bool = True) -> None:
        nonlocal seq
        for _ in range(count):
            seq += 1
            t0_us = server_base_us + seq * 250_000 - (0 if synced else offset_us)
            samples = np.full((frame_samples, 3), seq, dtype=np.int16)
            data_rx._process_datagram(
                pack_data(bytes.fromhex(sensor_id), seq, t0_us, samples), addr
            )

    stream(1, synced=False)
    complete_clock_sync(
        registry, sensor_id, offset_us=offset_us, now_mono_s=server_base_us / 1_000_000
    )
    stream(7)
    registry.update_from_hello(
        HelloMessage(
            sensor_id=bytes.fromhex(sensor_id),
            control_port=9075,
            sample_rate_hz=800,
            frame_samples=frame_samples,
            name="node",
            firmware_version="fw",
        ),
        (addr[0], 9075),
    )
    stream(5)
    result = writer.finalize_run("run-restart")

    assert result.manifest is not None
    assert result.manifest.sensor_loss(sensor_id) is None
    chunks = history_db.stored_chunks[sensor_id]
    assert [chunk.t0_us for chunk in chunks] == [
        server_base_us + frame * 250_000 for frame in range(2, 14)
    ]
    assert {chunk.sample_rate_hz for chunk in chunks} == {800}
    assert writer.shutdown()


def test_chunks_of_a_sensor_that_never_announces_its_rate_count_as_invalid() -> None:
    history_db = _StoringHistoryDb()
    writer = RunRawCaptureWriter(history_db=history_db, logger=logging.getLogger(__name__))
    writer.start_run("run-unannounced")

    for index in range(25):
        writer.capture_raw_samples(
            sensor_id="sensor-x", sample_rate_hz=None, t0_us=index, samples=_samples()
        )
    result = writer.finalize_run("run-unannounced")

    assert result.manifest is not None
    loss = result.manifest.sensor_loss("sensor-x")
    assert loss is not None
    assert loss.losses.invalid_chunk_count == 25
    assert history_db.stored_chunks == {}
    assert writer.shutdown()


def test_raw_capture_writer_finalize_timeout_returns_degraded_result() -> None:
    class HangingHistoryDb:
        def __init__(self) -> None:
            self.block_finalize = threading.Event()

        def append_raw_capture_chunk(self, _run_id: str, _chunk) -> None:
            return None

        def checkpoint_raw_capture(self, _run_id: str, **_anchors: object) -> None:
            return None

        def finalize_raw_capture(
            self,
            _run_id: str,
            *,
            run_start_monotonic_us: int | None = None,
            sensor_clock_sync=None,
            sensor_losses=None,
        ):
            del run_start_monotonic_us, sensor_clock_sync, sensor_losses
            self.block_finalize.wait()

    history_db = HangingHistoryDb()
    writer = RunRawCaptureWriter(
        history_db=history_db,
        logger=logging.getLogger(__name__),
    )
    writer.start_run("run-timeout")

    result = writer.finalize_run("run-timeout", timeout_s=0.1)

    assert result.status == "timeout"
    assert result.manifest is None
    assert result.error is not None
    history_db.block_finalize.set()
    assert writer.shutdown(timeout_s=1.0) is True


def test_raw_capture_writer_notifies_late_finalize_after_timeout() -> None:
    class HangingHistoryDb:
        def __init__(self) -> None:
            self.block_finalize = threading.Event()

        def append_raw_capture_chunk(self, _run_id: str, _chunk) -> None:
            return None

        def checkpoint_raw_capture(self, _run_id: str, **_anchors: object) -> None:
            return None

        def finalize_raw_capture(
            self,
            _run_id: str,
            *,
            run_start_monotonic_us: int | None = None,
            sensor_clock_sync=None,
            sensor_losses=None,
        ):
            del run_start_monotonic_us, sensor_clock_sync, sensor_losses
            self.block_finalize.wait()
            return None

    history_db = HangingHistoryDb()
    completed = threading.Event()
    late_results: list[tuple[str, str]] = []
    writer = RunRawCaptureWriter(
        history_db=history_db,
        logger=logging.getLogger(__name__),
        late_finalize_callback=lambda run_id, result: (
            late_results.append((run_id, result.status)),
            completed.set(),
        ),
    )
    writer.start_run("run-timeout-late")

    result = writer.finalize_run("run-timeout-late", timeout_s=0.1)
    history_db.block_finalize.set()

    assert result.status == "timeout"
    assert completed.wait(timeout=2.0)
    assert late_results == [("run-timeout-late", "completed")]
    assert writer.shutdown(timeout_s=1.0) is True


def test_raw_capture_writer_finalize_returns_enqueue_timeout_when_queue_stays_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    history_db = _FirstAppendBlocksHistoryDb()
    writer = RunRawCaptureWriter(
        history_db=history_db,
        logger=logging.getLogger(__name__),
    )
    writer.start_run("run-enqueue-timeout")
    writer.capture_raw_samples(
        sensor_id="sensor-a",
        sample_rate_hz=800,
        t0_us=1000,
        samples=_samples(),
    )
    assert history_db.first_started.wait(timeout=2.0)
    _overfill_capture_queue(writer, sensor_id="sensor-b", start_t0_us=1100)

    with monkeypatch.context() as patch:
        # Give up on the full queue after the shortest wait instead of the default second.
        patch.setattr(
            "vibesensor.recording.raw_capture_writer._CONTROL_REQUEST_ENQUEUE_TIMEOUT_S", 0.1
        )
        result = writer.finalize_run("run-enqueue-timeout")

    assert result.status == "enqueue_timeout"
    assert result.manifest is None
    assert result.error == "raw capture finalize enqueue timed out for run-enqueue-timeout"
    history_db.block_append.set()
    assert writer.shutdown(timeout_s=5.0) is True


def test_raw_capture_writer_finalize_failure_returns_failed_result() -> None:
    class FailingHistoryDb:
        def append_raw_capture_chunk(self, _run_id: str, _chunk) -> None:
            return None

        def checkpoint_raw_capture(self, _run_id: str, **_anchors: object) -> None:
            return None

        def finalize_raw_capture(
            self,
            _run_id: str,
            *,
            run_start_monotonic_us: int | None = None,
            sensor_clock_sync=None,
            sensor_losses=None,
        ):
            del run_start_monotonic_us, sensor_clock_sync, sensor_losses
            raise OSError("simulated finalize failure")

    writer = RunRawCaptureWriter(
        history_db=FailingHistoryDb(),
        logger=logging.getLogger(__name__),
    )
    writer.start_run("run-failed")

    result = writer.finalize_run("run-failed")

    assert result.status == "failed"
    assert result.manifest is None
    assert result.error is not None
    assert "simulated finalize failure" in result.error
    assert writer.shutdown(timeout_s=1.0) is True


def test_raw_capture_writer_shutdown_returns_false_when_queue_stays_full() -> None:
    history_db = _FirstAppendBlocksHistoryDb()
    writer = RunRawCaptureWriter(
        history_db=history_db,
        logger=logging.getLogger(__name__),
    )
    writer.start_run("run-shutdown-full")
    writer.capture_raw_samples(
        sensor_id="sensor-a",
        sample_rate_hz=800,
        t0_us=1000,
        samples=_samples(),
    )
    assert history_db.first_started.wait(timeout=2.0)
    _overfill_capture_queue(writer, sensor_id="sensor-b", start_t0_us=1100)

    assert writer.shutdown(timeout_s=0.1) is False

    history_db.block_append.set()
    assert writer.shutdown(timeout_s=5.0) is True


def test_a_chunk_racing_stop_is_written_before_the_run_is_finalized(
    history_db, tmp_path: Path
) -> None:
    """A chunk whose capture started before Stop lands in the run, not after its manifest.

    Stop's finalize may arrive while a sensor's chunk is being queued. If the
    chunk were queued behind the finalize request, the worker would reopen the
    finished run's files with a fresh stream: an index entry at sample 0 that
    points at an earlier chunk's bytes, a data file longer than the manifest,
    and two file handles left open.
    """
    create_recording_run(history_db, "run-race")
    writer = RunRawCaptureWriter(history_db=history_db, logger=logging.getLogger(__name__))
    writer.start_run("run-race", run_start_monotonic_us=0)

    def block(value: int) -> np.ndarray:
        return np.full((200, 3), value, dtype=np.int16)

    for index in range(2):
        writer.capture_raw_samples(
            sensor_id="aabbccddeeff",
            sample_rate_hz=800,
            t0_us=index * 250_000,
            samples=block(index + 1),
        )

    queue_ = writer._queue
    original_put_nowait = queue_.put_nowait
    original_put = queue_.put
    racing = threading.Event()
    finalize_queued = threading.Event()

    def put_nowait(item: object) -> None:
        if not racing.is_set():
            racing.set()
            # Give Stop's finalize the chance to queue ahead of this chunk.
            finalize_queued.wait(timeout=0.3)
        original_put_nowait(item)

    def put(item: object, *args: object, **kwargs: object) -> None:
        original_put(item, *args, **kwargs)
        finalize_queued.set()

    queue_.put_nowait = put_nowait  # type: ignore[method-assign]
    queue_.put = put  # type: ignore[method-assign]
    capture = threading.Thread(
        target=writer.capture_raw_samples,
        kwargs={
            "sensor_id": "aabbccddeeff",
            "sample_rate_hz": 800,
            "t0_us": 500_000,
            "samples": block(3),
        },
    )
    capture.start()
    assert racing.wait(timeout=2.0)
    result = writer.finalize_run("run-race")
    capture.join(timeout=2.0)
    assert writer.shutdown(timeout_s=2.0)

    assert result.completed and result.manifest is not None
    capture_ = history_db.load_raw_capture("run-race")
    assert capture_ is not None
    (sensor,) = capture_.sensors
    assert sensor.chunks.sample_start.tolist() == [0, 200, 400]
    assert sensor.chunks.t0_us.tolist() == [0, 250_000, 500_000]
    assert result.manifest.total_samples == 600
    data_path = tmp_path / RAW_CAPTURE_DIR_NAME / "run-race" / "aabbccddeeff.raw.i16le"
    assert data_path.stat().st_size == result.manifest.total_bytes
    assert sensor.samples_i16[400].tolist() == [3, 3, 3]


def test_a_sensor_that_never_announces_its_rate_holds_at_most_20_chunks() -> None:
    """Chunks wait for the sensor's rate (its HELLO) in a bounded hold; past it they
    count as invalid, and the held ones are written once the rate is known."""
    history_db = _StoringHistoryDb()
    writer = RunRawCaptureWriter(history_db=history_db, logger=logging.getLogger(__name__))
    writer.start_run("run-hold")

    for index in range(25):
        writer.capture_raw_samples(
            sensor_id="sensor-x", sample_rate_hz=None, t0_us=index, samples=_samples()
        )
    writer.capture_raw_samples(
        sensor_id="sensor-x", sample_rate_hz=800, t0_us=25, samples=_samples()
    )
    result = writer.finalize_run("run-hold")

    assert result.manifest is not None
    loss = result.manifest.sensor_loss("sensor-x")
    assert loss is not None
    assert loss.losses.invalid_chunk_count == 5
    assert [chunk.t0_us for chunk in history_db.stored_chunks["sensor-x"]] == [
        *range(20),
        25,
    ]
    assert writer.shutdown()


def test_chunks_of_a_stopped_run_written_after_the_next_started_stay_with_their_run() -> None:
    """Stop's finalize timed out behind a slow write and the next run started: the
    stopped run's remaining chunks neither count as the new run's raw samples nor
    save a checkpoint (which would carry the new run's start)."""

    class _SlowHistoryDb(_FirstAppendBlocksHistoryDb):
        def __init__(self) -> None:
            super().__init__()
            self.checkpoints: list[tuple[str, object]] = []

        def checkpoint_raw_capture(self, run_id: str, **anchors: object) -> None:
            self.checkpoints.append((run_id, anchors.get("run_start_monotonic_us")))

    history_db = _SlowHistoryDb()
    writer = RunRawCaptureWriter(history_db=history_db, logger=logging.getLogger(__name__))
    writer.start_run("run-a", run_start_monotonic_us=1_000)
    for index in range(3):
        writer.capture_raw_samples(
            sensor_id="aabbccddeeff", sample_rate_hz=800, t0_us=index, samples=_samples()
        )
    assert history_db.first_started.wait(timeout=2.0)
    assert writer.finalize_run("run-a", timeout_s=0.1).status == "timeout"
    writer.start_run("run-b", run_start_monotonic_us=2_000)

    history_db.block_append.set()
    assert writer.shutdown(timeout_s=2.0)

    assert writer.written_sample_count == 0
    assert history_db.checkpoints == []


class _StalledDiskHistoryDB(HistoryDB):
    """A real HistoryDB whose raw-capture appends wait until ``disk_back`` is set."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.first_append = threading.Event()
        self.disk_back = threading.Event()

    def append_raw_capture_chunk(self, run_id: str, chunk: RawCaptureChunk) -> None:
        self.first_append.set()
        self.disk_back.wait(timeout=10.0)
        super().append_raw_capture_chunk(run_id, chunk)


def _finalize_into_a_full_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[_StalledDiskHistoryDB, RunRawCaptureWriter, list[tuple[str, object]]]:
    """Stop a run while its chunks fill the writer's queue (the disk stalled)."""
    db = _StalledDiskHistoryDB(tmp_path / "history.db")
    create_recording_run(db, "run-full-queue")
    late: list[tuple[str, object]] = []
    writer = RunRawCaptureWriter(
        history_db=db,
        logger=logging.getLogger(__name__),
        late_finalize_callback=lambda run_id, result: late.append((run_id, result)),
    )
    writer.start_run("run-full-queue", run_start_monotonic_us=0)
    writer.capture_raw_samples(
        sensor_id="sensor-a", sample_rate_hz=800, t0_us=0, samples=_samples()
    )
    assert db.first_append.wait(timeout=2.0)
    _overfill_capture_queue(writer, sensor_id="sensor-a", start_t0_us=2500)
    with monkeypatch.context() as patch:
        patch.setattr(
            "vibesensor.recording.raw_capture_writer._CONTROL_REQUEST_ENQUEUE_TIMEOUT_S", 0.1
        )
        result = writer.finalize_run("run-full-queue")
    assert result.status == "enqueue_timeout"
    return db, writer, late


def _assert_finalized_late(
    db: HistoryDB, writer: RunRawCaptureWriter, late: list[tuple[str, object]]
) -> None:
    ((run_id, result),) = late
    assert run_id == "run-full-queue"
    assert result.status == "completed"  # type: ignore[attr-defined]
    manifest = db.get_raw_capture_manifest("run-full-queue")
    assert manifest is not None
    assert manifest == result.manifest  # type: ignore[attr-defined]
    # Every chunk that got into the queue is in the stored capture.
    assert manifest.total_samples == writer.written_sample_count
    capture = db.load_raw_capture("run-full-queue")
    assert capture is not None
    (sensor,) = capture.sensors
    assert sensor.samples_i16.shape == (manifest.total_samples, 3)


def test_a_finalize_that_could_not_be_queued_completes_once_the_queue_drains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stop gets ``enqueue_timeout`` at once; the manifest is stored and reported late.

    Before, the request was dropped: the run's files stayed open until the server
    stopped and no manifest was ever stored, so neither analysis nor export found
    the waveform.
    """
    db, writer, late = _finalize_into_a_full_queue(tmp_path, monkeypatch)
    try:
        db.disk_back.set()
        deadline = time.monotonic() + 10.0
        while not late and time.monotonic() < deadline:
            time.sleep(0.01)

        _assert_finalized_late(db, writer, late)
        assert writer.shutdown(timeout_s=5.0) is True
    finally:
        db.close()


def test_a_finalize_still_waiting_for_room_runs_when_the_writer_shuts_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shutdown that gets into the queue first finalizes the run before the worker ends."""
    monkeypatch.setattr(RunRawCaptureWriter, "_queue_when_room", lambda _self, _request: None)
    db, writer, late = _finalize_into_a_full_queue(tmp_path, monkeypatch)
    try:
        db.disk_back.set()
        assert writer.shutdown(timeout_s=10.0) is True

        _assert_finalized_late(db, writer, late)
    finally:
        db.close()
