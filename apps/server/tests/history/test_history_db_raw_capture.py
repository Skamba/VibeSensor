from __future__ import annotations

import errno
import io
import json
import shutil
import sqlite3
import zipfile
from pathlib import Path

import numpy as np
import pytest
from test_support.history_db_lifecycle import (
    build_history_db,
    create_completed_run,
    create_corrupted_history_db,
    create_recording_run,
)

from vibesensor.history.exports import HistoryExportService
from vibesensor.history.history_db import HistoryDB
from vibesensor.recording.raw_capture import (
    RawCaptureChunk,
    RawCaptureLossStats,
    RawCaptureSensorClockSync,
)
from vibesensor.web.history_services import ProjectedHistoryExportService


def _append_chunk(
    db,
    *,
    run_id: str,
    sensor_id: str,
    t0_us: int,
    samples: np.ndarray,
    sample_rate_hz: int = 800,
) -> None:
    chunk = RawCaptureChunk(
        sensor_id=sensor_id,
        sample_rate_hz=sample_rate_hz,
        t0_us=t0_us,
        sample_count=int(samples.shape[0]),
        samples_i16le=np.ascontiguousarray(samples, dtype=np.int16).tobytes(order="C"),
    )
    db.append_raw_capture_chunk(run_id, chunk)


def test_raw_capture_round_trip_persists_manifest_and_samples(
    db: HistoryDB,
) -> None:
    create_recording_run(db, "run-raw")
    first = np.asarray([[1, 2, 3], [4, 5, 6]], dtype=np.int16)
    second = np.asarray([[7, 8, 9]], dtype=np.int16)

    _append_chunk(db, run_id="run-raw", sensor_id="sensor-a", t0_us=1000, samples=first)
    _append_chunk(db, run_id="run-raw", sensor_id="sensor-a", t0_us=3500, samples=second)

    manifest = db.finalize_raw_capture(
        "run-raw",
        run_start_monotonic_us=1_234_567,
        sensor_clock_sync={
            "sensor-a": RawCaptureSensorClockSync(
                clock_domain="server_monotonic",
                proof_state="verified",
                observed_monotonic_us=1_300_000,
                last_sync_monotonic_us=1_299_000,
                sync_offset_us=5_000,
                sync_rtt_us=4_000,
            )
        },
    )

    assert manifest is not None
    assert manifest.total_samples == 3
    assert manifest.run_start_monotonic_us == 1_234_567
    assert manifest.sensor_manifest("sensor-a") is not None
    assert manifest.sensor_manifest("sensor-a").clock_sync is not None
    assert manifest.sensor_manifest("sensor-a").clock_sync.verified is True
    assert manifest.sensor_manifest("sensor-a").sample_rate_hz == 800
    assert manifest.sensor_manifest("sensor-a").declared_sample_rate_hz == 800
    assert manifest.sensor_manifest("sensor-a").sample_rate_proof_state == "observed_consistent"

    stored = db.get_run("run-raw")
    assert stored is not None
    assert stored.raw_capture_manifest == manifest

    loaded = db.load_raw_capture("run-raw")
    assert loaded is not None
    assert loaded.manifest.run_start_monotonic_us == 1_234_567
    sensor = loaded.sensor_data("sensor-a")
    assert sensor is not None
    assert sensor.manifest.clock_sync is not None
    assert sensor.manifest.clock_sync.sync_rtt_us == 4_000
    assert sensor.manifest.chunk_count == 2
    assert sensor.manifest.sample_count == 3
    assert len(sensor.chunks) == 2
    assert np.array_equal(sensor.samples_i16, np.vstack([first, second]))


def test_a_loaded_waveform_is_mapped_read_only_and_a_torn_index_line_is_skipped(
    tmp_path: Path, db: HistoryDB
) -> None:
    create_recording_run(db, "run-torn")
    first = np.asarray([[1, 2, 3], [4, 5, 6]], dtype=np.int16)
    second = np.asarray([[7, 8, 9]], dtype=np.int16)
    _append_chunk(db, run_id="run-torn", sensor_id="sensor-a", t0_us=1000, samples=first)
    _append_chunk(db, run_id="run-torn", sensor_id="sensor-a", t0_us=3500, samples=second)
    manifest = db.finalize_raw_capture("run-torn")
    assert manifest is not None
    sensor_manifest = manifest.sensor_manifest("sensor-a")
    assert sensor_manifest is not None
    # A power cut mid-write leaves half an index line behind.
    index_path = tmp_path / "raw-runs" / "run-torn" / sensor_manifest.index_file
    with index_path.open("a", encoding="utf-8") as handle:
        handle.write('{"sample_start": 3, "sample_co')

    loaded = db.load_raw_capture("run-torn")

    assert loaded is not None
    sensor = loaded.sensor_data("sensor-a")
    assert sensor is not None
    assert sensor.chunks.sample_start.tolist() == [0, 2]
    assert sensor.chunks.sample_count.tolist() == [2, 1]
    assert sensor.chunks.t0_us.tolist() == [1000, 3500]
    assert np.array_equal(sensor.samples_i16, np.vstack([first, second]))
    # Mapped from the file rather than copied into memory, and never written through.
    assert not sensor.samples_i16.flags.owndata
    assert not sensor.samples_i16.flags.writeable


def test_raw_capture_round_trip_persists_chunk_loss_counts_across_reload(
    tmp_path: Path, db: HistoryDB
) -> None:
    create_recording_run(db, "run-losses")
    samples = np.asarray([[1, 2, 3], [4, 5, 6]], dtype=np.int16)

    _append_chunk(db, run_id="run-losses", sensor_id="sensor-a", t0_us=1000, samples=samples)
    manifest = db.finalize_raw_capture(
        "run-losses",
        sensor_losses={
            "sensor-a": RawCaptureLossStats(
                udp_ingest_queue_drop_count=1,
                late_packet_chunk_count=1,
                queue_overflow_chunk_count=2,
            ),
            "sensor-b": RawCaptureLossStats(
                invalid_chunk_count=1,
                write_error_chunk_count=1,
            ),
        },
    )

    assert manifest is not None
    assert manifest.total_dropped_chunk_count == 5
    assert manifest.total_late_packet_chunk_count == 1
    assert manifest.losses.udp_ingest_queue_drop_count == 1
    assert manifest.losses.late_packet_chunk_count == 1
    assert manifest.losses.queue_overflow_chunk_count == 2
    assert manifest.losses.invalid_chunk_count == 1
    assert manifest.losses.write_error_chunk_count == 1
    assert manifest.sensor_loss("sensor-a") is not None
    assert manifest.sensor_loss("sensor-a").losses.udp_ingest_queue_drop_count == 1
    assert manifest.sensor_loss("sensor-a").losses.late_packet_chunk_count == 1
    assert manifest.sensor_loss("sensor-a").losses.queue_overflow_chunk_count == 2
    assert manifest.sensor_loss("sensor-b") is not None
    assert manifest.sensor_loss("sensor-b").losses.write_error_chunk_count == 1

    db.close()
    reopened = build_history_db(tmp_path)
    stored = reopened.get_run("run-losses")

    assert stored is not None
    assert stored.raw_capture_manifest is not None
    assert stored.raw_capture_manifest.total_dropped_chunk_count == 5
    assert stored.raw_capture_manifest.total_late_packet_chunk_count == 1
    assert stored.raw_capture_manifest.losses.udp_ingest_queue_drop_count == 1
    assert stored.raw_capture_manifest.losses.late_packet_chunk_count == 1
    assert stored.raw_capture_manifest.losses.invalid_chunk_count == 1
    assert stored.raw_capture_manifest.sensor_loss("sensor-b") is not None
    assert stored.raw_capture_manifest.sensor_loss("sensor-b").losses.invalid_chunk_count == 1


def test_delete_run_removes_raw_capture_artifacts(tmp_path: Path, db: HistoryDB) -> None:
    create_recording_run(db, "run-delete")
    samples = np.asarray([[11, 12, 13]], dtype=np.int16)

    _append_chunk(db, run_id="run-delete", sensor_id="sensor-a", t0_us=1000, samples=samples)
    manifest = db.finalize_raw_capture("run-delete")

    assert manifest is not None
    raw_dir = tmp_path / "raw-runs" / "run-delete"
    assert raw_dir.exists()

    db.finalize_run("run-delete", "2026-01-01T00:01:00Z")
    db.store_analysis_error("run-delete", "failed")
    assert db.delete_run_if_safe("run-delete") == (True, None)

    assert not raw_dir.exists()


def test_missing_raw_capture_files_keep_run_summary_and_report_missing(
    tmp_path: Path,
    db: HistoryDB,
) -> None:
    create_completed_run(db, "run-raw-gone")
    samples = np.asarray([[11, 12, 13]], dtype=np.int16)

    _append_chunk(db, run_id="run-raw-gone", sensor_id="sensor-a", t0_us=1000, samples=samples)
    manifest = db.finalize_raw_capture("run-raw-gone")

    assert manifest is not None
    raw_dir = tmp_path / "raw-runs" / "run-raw-gone"
    shutil.rmtree(raw_dir)

    stored = db.get_run("run-raw-gone")
    assert stored is not None
    assert stored.raw_capture_manifest is not None
    assert stored.artifact_availability is not None
    assert stored.artifact_availability.raw_capture == "missing"
    assert db.load_raw_capture("run-raw-gone") is None


def test_raw_capture_finalization_persists_corrected_observed_sample_rate(
    db: HistoryDB,
) -> None:
    create_recording_run(db, "run-observed-rate")
    samples = np.asarray([[1, 2, 3]] * 8, dtype=np.int16)

    _append_chunk(
        db,
        run_id="run-observed-rate",
        sensor_id="sensor-a",
        t0_us=1_000_000,
        samples=samples,
        sample_rate_hz=800,
    )
    _append_chunk(
        db,
        run_id="run-observed-rate",
        sensor_id="sensor-a",
        t0_us=1_010_256,
        samples=samples,
        sample_rate_hz=800,
    )

    manifest = db.finalize_raw_capture("run-observed-rate")

    assert manifest is not None
    sensor_manifest = manifest.sensor_manifest("sensor-a")
    assert sensor_manifest is not None
    assert sensor_manifest.sample_rate_hz == 780
    assert sensor_manifest.declared_sample_rate_hz == 800
    assert sensor_manifest.sample_rate_proof_state == "observed_consistent"


def test_pruning_a_run_for_space_removes_its_raw_capture(tmp_path: Path, db: HistoryDB) -> None:
    create_completed_run(db, "run-prune")
    samples = np.asarray([[21, 22, 23]], dtype=np.int16)

    _append_chunk(db, run_id="run-prune", sensor_id="sensor-a", t0_us=1000, samples=samples)
    manifest = db.finalize_raw_capture("run-prune")

    assert manifest is not None
    raw_dir = tmp_path / "raw-runs" / "run-prune"
    assert raw_dir.exists()

    assert db.prune_oldest_runs_for_free_space(1, disk_free_bytes=lambda: 0) == ["run-prune"]

    assert not raw_dir.exists()


async def test_history_list_counts_raw_samples_and_export_carries_the_raw_capture(
    db: HistoryDB,
) -> None:
    create_recording_run(db, "run-export")
    create_recording_run(db, "run-no-raw", started_at="2026-01-02T00:00:00Z")
    sensor_a = np.asarray([[1, 2, 3], [4, 5, 6], [7, 8, 9]], dtype=np.int16)
    sensor_b = np.asarray([[-1, -2, -3], [-4, -5, -6]], dtype=np.int16)
    _append_chunk(db, run_id="run-export", sensor_id="sensor-a", t0_us=1000, samples=sensor_a)
    _append_chunk(db, run_id="run-export", sensor_id="sensor-b", t0_us=1000, samples=sensor_b)
    db.finalize_raw_capture("run-export")

    counts = {entry.run_id: entry.raw_sample_count for entry in db.list_runs()}
    assert counts == {"run-export": 5, "run-no-raw": None}

    export = await ProjectedHistoryExportService(HistoryExportService(db)).build_export(
        "run-export"
    )
    with zipfile.ZipFile(io.BytesIO(b"".join(export.iter_bytes()))) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("raw-capture/manifest.json"))
        raw_a = archive.read("raw-capture/sensor-a.raw.i16le")
        index_b = archive.read("raw-capture/sensor-b.index.jsonl").decode()

    assert names == {
        "run-export.json",
        "run-export_analysis_windows.csv",
        "raw-capture/manifest.json",
        "raw-capture/sensor-a.raw.i16le",
        "raw-capture/sensor-a.index.jsonl",
        "raw-capture/sensor-b.raw.i16le",
        "raw-capture/sensor-b.index.jsonl",
    }
    assert manifest["total_samples"] == 5
    assert np.array_equal(np.frombuffer(raw_a, dtype="<i2").reshape(-1, 3), sensor_a)
    assert json.loads(index_b)["sample_count"] == 2


def test_an_unreadable_raw_capture_manifest_is_not_offered_as_available(
    tmp_path: Path,
    db: HistoryDB,
) -> None:
    """The run said its raw capture was available while export and analysis went without it."""
    create_completed_run(db, "run-raw-corrupt")
    samples = np.asarray([[11, 12, 13]], dtype=np.int16)
    _append_chunk(db, run_id="run-raw-corrupt", sensor_id="sensor-a", t0_us=1000, samples=samples)
    assert db.finalize_raw_capture("run-raw-corrupt") is not None
    with sqlite3.connect(db.db_path) as conn:
        conn.execute(
            "UPDATE runs SET raw_capture_manifest_json = ? WHERE run_id = ?",
            (json.dumps({"run_id": "run-raw-corrupt"}), "run-raw-corrupt"),
        )
    conn.close()

    stored = db.get_run("run-raw-corrupt")
    listed = next(run for run in db.list_runs() if run.run_id == "run-raw-corrupt")

    assert db.raw_capture_files("run-raw-corrupt") == ()
    assert stored is not None
    assert stored.lifecycle.raw_capture == "missing"
    assert listed.lifecycle.raw_capture == "missing"


def test_a_write_disabled_db_stores_no_raw_capture_and_leaves_no_files(tmp_path: Path) -> None:
    """No run row or manifest can be stored there, so nothing would find the files again."""
    db = HistoryDB(create_corrupted_history_db(tmp_path))
    try:
        assert db.corruption_detected
        with pytest.raises(sqlite3.DatabaseError, match="Writes are disabled"):
            _append_chunk(
                db,
                run_id="run-new",
                sensor_id="sensor-a",
                t0_us=1000,
                samples=np.zeros((4, 3), dtype=np.int16),
            )

        assert db.finalize_raw_capture("run-new") is None
        assert not (tmp_path / "raw-runs" / "run-new").exists()
    finally:
        db.close()


class _DiskFillingFileIO(io.FileIO):
    """A raw capture file whose writes are short, as on a nearly full disk.

    Each write stores at most ``max_bytes``; with ``fail_after`` set, the write
    that would pass that many bytes in total stores what fits and then raises
    ENOSPC, as the next write after a short one does. With ``stores_nothing``
    set, each write stores nothing and returns 0.
    """

    max_bytes = 5
    fail_after: int | None = None
    stores_nothing = False
    total = 0
    zero_writes = 0

    def write(self, data) -> int:
        if type(self).stores_nothing:
            type(self).zero_writes += 1
            # A writer that keeps calling write() after a 0 never ends.
            assert type(self).zero_writes < 100, "write() kept being called after it stored 0"
            return 0
        view = memoryview(data)[: type(self).max_bytes]
        limit = type(self).fail_after
        if limit is not None and type(self).total + len(view) > limit:
            room = max(0, limit - type(self).total)
            if room:
                type(self).total += super().write(view[:room])
                return room
            raise OSError(errno.ENOSPC, "No space left on device")
        written = super().write(view)
        type(self).total += written
        return written


def _open_as_disk_filling(monkeypatch: pytest.MonkeyPatch, suffix: str) -> type[_DiskFillingFileIO]:
    """Open every raw capture file named ``*<suffix>`` appended to as a ``_DiskFillingFileIO``."""

    class _Files(_DiskFillingFileIO):
        total = 0
        zero_writes = 0

    real_open = Path.open

    def _open(self: Path, mode: str = "r", *args, **kwargs):
        if mode == "ab" and self.name.endswith(suffix):
            return _Files(self, "ab")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _open)
    return _Files


@pytest.fixture
def disk_filling_data_files(monkeypatch: pytest.MonkeyPatch) -> type[_DiskFillingFileIO]:
    """The raw data files (``*.raw.i16le``) as ``_DiskFillingFileIO``."""
    return _open_as_disk_filling(monkeypatch, ".raw.i16le")


@pytest.fixture
def disk_filling_index_files(monkeypatch: pytest.MonkeyPatch) -> type[_DiskFillingFileIO]:
    """The chunk index files (``*.index.jsonl``) as ``_DiskFillingFileIO``."""
    return _open_as_disk_filling(monkeypatch, ".index.jsonl")


def _stored_sensor_a(db: HistoryDB, run_id: str):
    assert db.finalize_raw_capture(run_id) is not None
    loaded = db.load_raw_capture(run_id)
    assert loaded is not None
    sensor = loaded.sensor_data("sensor-a")
    assert sensor is not None
    return sensor


def test_short_writes_still_store_every_sample_in_place(
    db: HistoryDB, disk_filling_data_files: type[_DiskFillingFileIO]
) -> None:
    create_recording_run(db, "run-short")
    first = np.arange(6, dtype=np.int16).reshape(2, 3)
    second = np.arange(6, 15, dtype=np.int16).reshape(3, 3)
    _append_chunk(db, run_id="run-short", sensor_id="sensor-a", t0_us=1000, samples=first)
    _append_chunk(db, run_id="run-short", sensor_id="sensor-a", t0_us=3500, samples=second)
    assert db.finalize_raw_capture("run-short") is not None

    loaded = db.load_raw_capture("run-short")

    assert loaded is not None
    sensor = loaded.sensor_data("sensor-a")
    assert sensor is not None
    assert np.array_equal(sensor.samples_i16, np.vstack([first, second]))


def test_a_chunk_the_full_disk_cut_short_is_dropped_whole(
    db: HistoryDB, disk_filling_data_files: type[_DiskFillingFileIO]
) -> None:
    """The partial chunk would leave a file of no whole samples and shift every later chunk."""
    create_recording_run(db, "run-full")
    first = np.arange(6, dtype=np.int16).reshape(2, 3)
    lost = np.full((2, 3), 7, dtype=np.int16)
    third = np.full((1, 3), 9, dtype=np.int16)
    _append_chunk(db, run_id="run-full", sensor_id="sensor-a", t0_us=1000, samples=first)
    disk_filling_data_files.fail_after = first.nbytes + 7  # part of the second chunk fits

    with pytest.raises(OSError, match="No space left"):
        _append_chunk(db, run_id="run-full", sensor_id="sensor-a", t0_us=3500, samples=lost)
    disk_filling_data_files.fail_after = None  # space freed again
    _append_chunk(db, run_id="run-full", sensor_id="sensor-a", t0_us=6000, samples=third)
    manifest = db.finalize_raw_capture("run-full")

    assert manifest is not None
    assert manifest.total_samples == 3
    loaded = db.load_raw_capture("run-full")
    assert loaded is not None
    sensor = loaded.sensor_data("sensor-a")
    assert sensor is not None
    assert sensor.chunks.sample_start.tolist() == [0, 2]
    assert sensor.chunks.t0_us.tolist() == [1000, 6000]
    assert np.array_equal(sensor.samples_i16, np.vstack([first, third]))


def test_a_data_file_of_no_whole_samples_is_analysed_without(tmp_path: Path, db: HistoryDB) -> None:
    """Like an unreadable manifest: the run is analysed without its raw capture."""
    create_recording_run(db, "run-partial")
    samples = np.asarray([[1, 2, 3], [4, 5, 6]], dtype=np.int16)
    _append_chunk(db, run_id="run-partial", sensor_id="sensor-a", t0_us=1000, samples=samples)
    manifest = db.finalize_raw_capture("run-partial")
    assert manifest is not None
    sensor_manifest = manifest.sensor_manifest("sensor-a")
    assert sensor_manifest is not None
    with (tmp_path / "raw-runs" / "run-partial" / sensor_manifest.data_file).open("ab") as handle:
        handle.write(b"\x00")

    assert db.load_raw_capture("run-partial") is None


@pytest.mark.parametrize("lost_chunks", [2, 3])
def test_chunks_the_full_disk_cut_short_in_a_row_leave_later_chunks_in_place(
    db: HistoryDB, disk_filling_data_files: type[_DiskFillingFileIO], lost_chunks: int
) -> None:
    """Each failed chunk is cut back to where the last stored one ended.

    After a chunk cut short, the next failed one was cut back to the first one's
    end of write, not to the last stored sample: a partial chunk (or a hole)
    stayed in the file and every later chunk was read from the wrong place.
    """
    create_recording_run(db, "run-full")
    first = np.arange(6, dtype=np.int16).reshape(2, 3)
    later = np.full((1, 3), 9, dtype=np.int16)
    _append_chunk(db, run_id="run-full", sensor_id="sensor-a", t0_us=1000, samples=first)
    disk_filling_data_files.fail_after = first.nbytes + 7  # part of the next chunk fits
    for index in range(lost_chunks):
        with pytest.raises(OSError, match="No space left"):
            _append_chunk(
                db,
                run_id="run-full",
                sensor_id="sensor-a",
                t0_us=3500 + 2500 * index,
                samples=np.full((2, 3), 7, dtype=np.int16),
            )
    disk_filling_data_files.fail_after = None  # space freed again
    _append_chunk(db, run_id="run-full", sensor_id="sensor-a", t0_us=20_000, samples=later)

    sensor = _stored_sensor_a(db, "run-full")

    assert sensor.chunks.sample_start.tolist() == [0, 2]
    assert sensor.chunks.t0_us.tolist() == [1000, 20_000]
    assert np.array_equal(sensor.samples_i16, np.vstack([first, later]))


def test_a_chunk_whose_index_line_the_full_disk_cut_short_is_dropped_whole(
    db: HistoryDB, disk_filling_index_files: type[_DiskFillingFileIO]
) -> None:
    """A partial index line would merge with the next one and hide that chunk."""
    create_recording_run(db, "run-index")
    first = np.arange(6, dtype=np.int16).reshape(2, 3)
    later = np.full((1, 3), 9, dtype=np.int16)
    _append_chunk(db, run_id="run-index", sensor_id="sensor-a", t0_us=1000, samples=first)
    # The samples are stored, then only part of the index line fits.
    disk_filling_index_files.fail_after = disk_filling_index_files.total + 20
    with pytest.raises(OSError, match="No space left"):
        _append_chunk(
            db,
            run_id="run-index",
            sensor_id="sensor-a",
            t0_us=3500,
            samples=np.full((2, 3), 7, dtype=np.int16),
        )
    disk_filling_index_files.fail_after = None
    _append_chunk(db, run_id="run-index", sensor_id="sensor-a", t0_us=6000, samples=later)

    sensor = _stored_sensor_a(db, "run-index")

    assert sensor.chunks.sample_start.tolist() == [0, 2]
    assert sensor.chunks.t0_us.tolist() == [1000, 6000]
    assert np.array_equal(sensor.samples_i16, np.vstack([first, later]))


def test_a_write_that_stores_nothing_fails_the_chunk_instead_of_retrying_forever(
    db: HistoryDB, disk_filling_data_files: type[_DiskFillingFileIO]
) -> None:
    create_recording_run(db, "run-zero")
    first = np.arange(6, dtype=np.int16).reshape(2, 3)
    disk_filling_data_files.stores_nothing = True
    with pytest.raises(OSError, match="wrote nothing"):
        _append_chunk(db, run_id="run-zero", sensor_id="sensor-a", t0_us=1000, samples=first)
    disk_filling_data_files.stores_nothing = False
    _append_chunk(db, run_id="run-zero", sensor_id="sensor-a", t0_us=3500, samples=first)

    sensor = _stored_sensor_a(db, "run-zero")

    assert sensor.chunks.t0_us.tolist() == [3500]
    assert np.array_equal(sensor.samples_i16, first)
