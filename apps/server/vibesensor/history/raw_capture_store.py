"""File-backed raw waveform artifact store for history runs."""

from __future__ import annotations

import errno
import logging
import os
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import BinaryIO

import msgspec
import numpy as np

from vibesensor.common.json_contract import JsonContract
from vibesensor.common.json_utils import safe_json_dumps, safe_json_loads
from vibesensor.common.time_utils import utc_now_iso
from vibesensor.recording.raw_capture import (
    RawCaptureChunk,
    RawCaptureChunkIndex,
    RawCaptureChunkTable,
    RawCaptureLossStats,
    RawCaptureManifest,
    RawCaptureSampleRateProofState,
    RawCaptureSensorClockSync,
    RawCaptureSensorData,
    RawCaptureSensorLossStats,
    RawCaptureSensorManifest,
    RawRunCapture,
    StoredSensorId,
)

LOGGER = logging.getLogger(__name__)

_AXIS_COUNT = 3
_BYTES_PER_AXIS = 2
_BYTES_PER_SAMPLE = _AXIS_COUNT * _BYTES_PER_AXIS
_MANIFEST_FILE_NAME = "manifest.json"
_CHECKPOINT_FILE_NAME = "checkpoint.json"
_DATA_SUFFIX = ".raw.i16le"
_INDEX_SUFFIX = ".index.jsonl"
RAW_CAPTURE_DIR_NAME = "raw-runs"
_DECLARED_SAMPLE_RATE_ALIGNMENT_TOLERANCE = 0.01


@dataclass(slots=True, kw_only=True)
class _SensorFiles:
    """One sensor's data and index files, and the chunks they hold."""

    sensor_id: str
    declared_sample_rate_hz: int
    data_path: Path
    index_path: Path
    sample_count: int = 0
    chunk_count: int = 0
    bytes_written: int = 0
    first_t0_us: int | None = None
    last_t0_us: int | None = None

    def count_chunk(self, *, sample_count: int, t0_us: int) -> None:
        self.sample_count += sample_count
        self.chunk_count += 1
        self.bytes_written += sample_count * _BYTES_PER_SAMPLE
        if self.first_t0_us is None:
            self.first_t0_us = t0_us
        self.last_t0_us = t0_us


@dataclass(slots=True, kw_only=True)
class _OpenSensorFiles(_SensorFiles):
    """The files of a sensor still recording.

    The handles are unbuffered, so every chunk reaches the OS as it is written
    and a server crash loses nothing; a power cut loses what was not yet synced.
    """

    data_handle: BinaryIO
    index_handle: BinaryIO
    # The files' sizes after the last stored chunk: a failed chunk is cut back to
    # them. Not the handles' positions, which a cut leaves past the end.
    data_file_bytes: int
    index_file_bytes: int

    def close(self) -> None:
        self.data_handle.close()
        self.index_handle.close()


@dataclass(frozen=True, slots=True)
class _CheckpointSensor(JsonContract):
    sensor_id: StoredSensorId
    sample_rate_hz: int
    clock_sync: RawCaptureSensorClockSync | None = None


@dataclass(frozen=True, slots=True)
class _RecordingCheckpoint(JsonContract):
    """What finalizing needs that the chunk files do not hold, saved while recording.

    A run cut off before Stop (power lost, server killed) has no manifest; the
    startup recovery rebuilds one from the chunk files plus this checkpoint.
    """

    run_start_monotonic_us: int | None = None
    sensors: tuple[_CheckpointSensor, ...] = ()


class HistoryRawCaptureStore:
    """Store raw waveform artifacts in deterministic per-run directories."""

    __slots__ = ("_base_dir", "_data_dir", "_lock", "_open_runs")

    def __init__(self, *, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._base_dir = data_dir / RAW_CAPTURE_DIR_NAME
        self._lock = RLock()
        self._open_runs: dict[str, dict[str, _OpenSensorFiles]] = {}

    def append_chunk(self, run_id: str, chunk: RawCaptureChunk) -> None:
        with self._lock:
            stream = self._ensure_stream(run_id, chunk.sensor_id, chunk.sample_rate_hz)
            if stream.declared_sample_rate_hz != chunk.sample_rate_hz:
                raise ValueError(
                    f"raw capture sample-rate mismatch for {chunk.sensor_id}: "
                    f"{stream.declared_sample_rate_hz} != {chunk.sample_rate_hz}"
                )
            index_line = (
                safe_json_dumps(
                    RawCaptureChunkIndex(
                        sample_start=stream.sample_count,
                        sample_count=chunk.sample_count,
                        t0_us=chunk.t0_us,
                        byte_offset=stream.bytes_written,
                    ).to_json_object()
                )
                + "\n"
            ).encode("utf-8")
            # An unbuffered write may store only part of the chunk (a full disk):
            # write the rest, or cut both files back to where the last stored chunk
            # ended, so neither holds a partial sample or index line that misplaces
            # the rest, however many chunks in a row fail.
            try:
                _write_all(stream.data_handle, chunk.samples_i16le)
                _write_all(stream.index_handle, index_line)
            except OSError:
                _truncate_after_failed_write(stream.data_handle, stream.data_file_bytes)
                _truncate_after_failed_write(stream.index_handle, stream.index_file_bytes)
                raise
            stream.data_file_bytes += len(chunk.samples_i16le)
            stream.index_file_bytes += len(index_line)
            stream.count_chunk(sample_count=chunk.sample_count, t0_us=chunk.t0_us)

    def finalize_run(
        self,
        run_id: str,
        *,
        run_start_monotonic_us: int | None = None,
        sensor_clock_sync: Mapping[str, RawCaptureSensorClockSync] | None = None,
        sensor_losses: Mapping[str, RawCaptureLossStats] | None = None,
    ) -> RawCaptureManifest | None:
        with self._lock:
            streams = self._open_runs.pop(run_id, None)
        if not streams:
            self.delete_run_artifacts(run_id)
            return None
        for stream in streams.values():
            stream.close()
        return self._write_manifest(
            run_id,
            [streams[sensor_id] for sensor_id in sorted(streams)],
            run_start_monotonic_us=run_start_monotonic_us,
            sensor_clock_sync=sensor_clock_sync,
            sensor_losses=sensor_losses,
        )

    def checkpoint_run(
        self,
        run_id: str,
        *,
        run_start_monotonic_us: int | None,
        sensor_clock_sync: Mapping[str, RawCaptureSensorClockSync] | None,
    ) -> None:
        """Sync the run's chunk files to the disk and save its checkpoint.

        Called every few seconds while recording, so a run cut off by a power
        cut loses at most those seconds and keeps the anchors its replay needs.
        """
        with self._lock:
            streams = self._open_runs.get(run_id)
            if not streams:
                return
            for stream in streams.values():
                os.fsync(stream.data_handle.fileno())
                os.fsync(stream.index_handle.fileno())
            checkpoint = _RecordingCheckpoint(
                run_start_monotonic_us=run_start_monotonic_us,
                sensors=tuple(
                    _CheckpointSensor(
                        sensor_id=sensor_id,
                        sample_rate_hz=streams[sensor_id].declared_sample_rate_hz,
                        clock_sync=(sensor_clock_sync or {}).get(sensor_id),
                    )
                    for sensor_id in sorted(streams)
                ),
            )
        run_dir = self.run_dir(run_id)
        temp_path = run_dir / f"{_CHECKPOINT_FILE_NAME}.tmp"
        with temp_path.open("wb") as handle:
            handle.write(safe_json_dumps(checkpoint.to_json_object()).encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, run_dir / _CHECKPOINT_FILE_NAME)

    def recover_run(self, run_id: str) -> RawCaptureManifest | None:
        """Rebuild the manifest of a run cut off before Stop from its files on disk.

        Each sensor keeps the longest run of whole chunks its data file holds; a
        chunk the cut left half written is cut off its data and index files. The
        run start and clock proof come from the last checkpoint; a sensor it does
        not cover has no clock proof, so its windows are not replayed. ``None``
        when no chunk survived.
        """
        run_dir = self.run_dir(run_id)
        checkpoint = _load_checkpoint(run_dir / _CHECKPOINT_FILE_NAME)
        checkpoint_sensors = {sensor.sensor_id: sensor for sensor in checkpoint.sensors}
        sensors: list[_SensorFiles] = []
        index_paths = sorted(run_dir.glob(f"*{_INDEX_SUFFIX}")) if run_dir.is_dir() else []
        for index_path in index_paths:
            sensor_id = index_path.name.removesuffix(_INDEX_SUFFIX)
            checkpoint_sensor = checkpoint_sensors.get(sensor_id)
            recovered = _recover_sensor_files(
                sensor_id,
                data_path=run_dir / f"{sensor_id}{_DATA_SUFFIX}",
                index_path=index_path,
                declared_sample_rate_hz=(
                    checkpoint_sensor.sample_rate_hz if checkpoint_sensor is not None else 0
                ),
            )
            if recovered is not None:
                sensors.append(recovered)
        if not sensors:
            self.delete_run_artifacts(run_id)
            return None
        return self._write_manifest(
            run_id,
            sensors,
            run_start_monotonic_us=checkpoint.run_start_monotonic_us,
            sensor_clock_sync={
                sensor.sensor_id: sensor.clock_sync
                for sensor in checkpoint.sensors
                if sensor.clock_sync is not None
            },
            sensor_losses=None,
        )

    def _write_manifest(
        self,
        run_id: str,
        sensors: Sequence[_SensorFiles],
        *,
        run_start_monotonic_us: int | None,
        sensor_clock_sync: Mapping[str, RawCaptureSensorClockSync] | None,
        sensor_losses: Mapping[str, RawCaptureLossStats] | None,
    ) -> RawCaptureManifest:
        sensor_manifests: list[RawCaptureSensorManifest] = []
        for sensor in sensors:
            sample_rate_hz, proof_state = _prove_sample_rate(
                sensor.declared_sample_rate_hz, _load_chunk_table(sensor.index_path)
            )
            sensor_manifests.append(
                RawCaptureSensorManifest(
                    sensor_id=sensor.sensor_id,
                    sample_rate_hz=sample_rate_hz,
                    data_file=sensor.data_path.name,
                    index_file=sensor.index_path.name,
                    sample_count=sensor.sample_count,
                    chunk_count=sensor.chunk_count,
                    bytes_written=sensor.bytes_written,
                    first_t0_us=sensor.first_t0_us,
                    last_t0_us=sensor.last_t0_us,
                    clock_sync=(sensor_clock_sync or {}).get(sensor.sensor_id),
                    declared_sample_rate_hz=sensor.declared_sample_rate_hz or None,
                    sample_rate_proof_state=proof_state,
                )
            )
        sensor_loss_rows = [
            RawCaptureSensorLossStats(sensor_id=sensor_id, losses=losses)
            for sensor_id, losses in sorted((sensor_losses or {}).items())
            if losses.total_loss_event_count > 0
        ]
        total_losses = RawCaptureLossStats()
        for row in sensor_loss_rows:
            total_losses = total_losses.merged(row.losses)
        manifest = RawCaptureManifest(
            run_id=run_id,
            relative_dir=str(Path(RAW_CAPTURE_DIR_NAME) / run_id),
            sensors=tuple(sensor_manifests),
            total_samples=sum(sensor.sample_count for sensor in sensors),
            total_bytes=sum(sensor.bytes_written for sensor in sensors),
            created_at=utc_now_iso(),
            run_start_monotonic_us=run_start_monotonic_us,
            sensor_losses=tuple(sensor_loss_rows),
            losses=total_losses,
        )
        run_dir = self.run_dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / _MANIFEST_FILE_NAME).write_text(
            safe_json_dumps(manifest.to_json_object()),
            encoding="utf-8",
        )
        (run_dir / _CHECKPOINT_FILE_NAME).unlink(missing_ok=True)
        return manifest

    def load_capture(self, manifest: RawCaptureManifest) -> RawRunCapture:
        """Map each sensor's waveform read-only from disk and load its chunk index.

        The waveform is not copied into memory: replay reads only the analysed
        windows, and the kernel can drop those pages again under memory pressure.
        """
        run_dir = self._data_dir / manifest.relative_dir
        sensors: list[RawCaptureSensorData] = []
        for sensor_manifest in manifest.sensors:
            data_path = run_dir / sensor_manifest.data_file
            index_path = run_dir / sensor_manifest.index_file
            sensors.append(
                RawCaptureSensorData(
                    manifest=sensor_manifest,
                    samples_i16=_map_sensor_samples(data_path),
                    chunks=_load_chunk_table(index_path),
                )
            )
        return RawRunCapture(manifest=manifest, sensors=tuple(sensors))

    def delete_run_artifacts(self, run_id: str) -> None:
        with self._lock:
            streams = self._open_runs.pop(run_id, None)
        for stream in (streams or {}).values():
            stream.close()
        shutil.rmtree(self.run_dir(run_id), ignore_errors=True)

    def close(self) -> None:
        """Close the files of runs still recording; their data stays on disk.

        Writes are unbuffered, so nothing is lost: a run left open here is
        recovered at the next start like one cut off by a power loss.
        """
        with self._lock:
            open_runs, self._open_runs = self._open_runs, {}
        for streams in open_runs.values():
            for stream in streams.values():
                stream.close()

    def has_run_artifacts(self, run_id: str) -> bool:
        return self.run_dir(run_id).exists()

    def run_dir(self, run_id: str) -> Path:
        return self._base_dir / run_id

    def artifact_files(self, manifest: RawCaptureManifest) -> tuple[Path, ...]:
        """The manifest file plus each sensor's data and index file that exist on disk."""
        run_dir = self.run_dir(manifest.run_id)
        names = [_MANIFEST_FILE_NAME]
        for sensor in manifest.sensors:
            names += [sensor.data_file, sensor.index_file]
        return tuple(path for name in names if (path := run_dir / name).is_file())

    def _ensure_stream(
        self,
        run_id: str,
        sensor_id: str,
        sample_rate_hz: int,
    ) -> _OpenSensorFiles:
        run_streams = self._open_runs.setdefault(run_id, {})
        existing = run_streams.get(sensor_id)
        if existing is not None:
            return existing
        run_dir = self.run_dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        data_path = run_dir / f"{sensor_id}{_DATA_SUFFIX}"
        index_path = run_dir / f"{sensor_id}{_INDEX_SUFFIX}"
        data_handle = data_path.open("ab", buffering=0)
        try:
            index_handle = index_path.open("ab", buffering=0)
        except BaseException:
            data_handle.close()
            raise
        stream = _OpenSensorFiles(
            sensor_id=sensor_id,
            declared_sample_rate_hz=sample_rate_hz,
            data_path=data_path,
            index_path=index_path,
            data_handle=data_handle,
            index_handle=index_handle,
            data_file_bytes=os.fstat(data_handle.fileno()).st_size,
            index_file_bytes=os.fstat(index_handle.fileno()).st_size,
        )
        run_streams[sensor_id] = stream
        return stream


def _write_all(handle: BinaryIO, payload: bytes) -> None:
    """Write all of *payload*; an unbuffered handle may take only part per call."""
    view = memoryview(payload)
    while view:
        written = handle.write(view)
        if not written:
            raise OSError(errno.EIO, f"wrote nothing of {len(view)} remaining byte(s)")
        view = view[written:]


def _truncate_after_failed_write(handle: BinaryIO, size: int) -> None:
    try:
        handle.truncate(size)
    except OSError:
        LOGGER.warning("Could not cut %s back after a failed write", handle.name, exc_info=True)


def _prove_sample_rate(
    declared_rate_hz: int, chunks: RawCaptureChunkTable
) -> tuple[int, RawCaptureSampleRateProofState]:
    """The rate the chunk times show, and how it was established.

    A rate within tolerance of the declared one (0: none known) is taken as that one.
    """
    # Chronological like the replay timeline, so a reordered chunk is not a step.
    order = np.lexsort((chunks.sample_start, chunks.t0_us))
    previous_counts = chunks.sample_count[order][:-1]
    delta_t_us = np.diff(chunks.t0_us[order])
    steps = (previous_counts > 0) & (delta_t_us > 0)
    observed_rates_hz = (previous_counts[steps] * 1_000_000.0) / delta_t_us[steps]
    # A dropped chunk or a sensor clock step breaks a chunk-to-chunk step; the
    # median ignores it, and the replay timeline splits there and skips only the
    # windows that cross it.
    observed_hz = round(float(np.median(observed_rates_hz))) if observed_rates_hz.size else 0
    if observed_hz <= 0:
        return declared_rate_hz, "declared_only" if declared_rate_hz else "missing"
    tolerance_hz = _DECLARED_SAMPLE_RATE_ALIGNMENT_TOLERANCE * declared_rate_hz
    if declared_rate_hz and abs(observed_hz - declared_rate_hz) <= tolerance_hz:
        return declared_rate_hz, "observed_consistent"
    return observed_hz, "observed_consistent"


def _load_checkpoint(path: Path) -> _RecordingCheckpoint:
    """The run's last checkpoint; empty when it is missing or unreadable."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return _RecordingCheckpoint()
    parsed = safe_json_loads(text, context=f"raw capture checkpoint {path}")
    if not isinstance(parsed, dict):
        return _RecordingCheckpoint()
    try:
        return _RecordingCheckpoint.from_mapping(parsed)
    except ValueError:
        LOGGER.warning("Ignoring unreadable raw capture checkpoint %s", path)
        return _RecordingCheckpoint()


def _recover_sensor_files(
    sensor_id: str,
    *,
    data_path: Path,
    index_path: Path,
    declared_sample_rate_hz: int,
) -> _SensorFiles | None:
    """Keep the leading chunks whose index line and samples both reached the disk.

    Truncates the data file to those chunks and rewrites the index without the
    lines after them, so the files agree with the manifest built from them.
    """
    files = _SensorFiles(
        sensor_id=sensor_id,
        declared_sample_rate_hz=declared_sample_rate_hz,
        data_path=data_path,
        index_path=index_path,
    )
    data_bytes = data_path.stat().st_size if data_path.is_file() else 0
    kept_lines: list[bytes] = []
    with index_path.open("rb") as handle:
        for line in handle:
            try:
                row = _CHUNK_INDEX_ROW_DECODER.decode(line)
            except msgspec.DecodeError:
                break
            chunk_end_bytes = (row.sample_start + row.sample_count) * _BYTES_PER_SAMPLE
            if (
                row.sample_start != files.sample_count
                or row.sample_count <= 0
                or chunk_end_bytes > data_bytes
            ):
                break
            kept_lines.append(line if line.endswith(b"\n") else line + b"\n")
            files.count_chunk(sample_count=row.sample_count, t0_us=row.t0_us)
    if not kept_lines:
        return None
    if data_bytes != files.bytes_written:
        with data_path.open("r+b") as handle:
            handle.truncate(files.bytes_written)
    index_path.write_bytes(b"".join(kept_lines))
    return files


class _ChunkIndexRow(msgspec.Struct):
    sample_start: int
    sample_count: int
    t0_us: int


_CHUNK_INDEX_ROW_DECODER = msgspec.json.Decoder(_ChunkIndexRow, strict=False)


def _load_chunk_table(index_path: Path) -> RawCaptureChunkTable:
    """Read a sensor's JSONL chunk index into columns; an unreadable line is skipped."""
    columns: tuple[list[int], list[int], list[int]] = ([], [], [])
    if index_path.exists():
        with index_path.open("rb") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    row = _CHUNK_INDEX_ROW_DECODER.decode(line)
                except msgspec.DecodeError:
                    LOGGER.warning("Skipping unreadable raw capture index line in %s", index_path)
                    continue
                columns[0].append(row.sample_start)
                columns[1].append(row.sample_count)
                columns[2].append(row.t0_us)
    return RawCaptureChunkTable(
        sample_start=np.array(columns[0], dtype=np.int64),
        sample_count=np.array(columns[1], dtype=np.int64),
        t0_us=np.array(columns[2], dtype=np.int64),
    )


def _map_sensor_samples(data_path: Path) -> np.ndarray:
    """Map a sensor's interleaved little-endian int16 x/y/z file as a read-only ``(n, 3)`` array."""
    size_bytes = data_path.stat().st_size
    if size_bytes % _BYTES_PER_SAMPLE != 0:
        raise ValueError(
            f"raw capture {data_path} length {size_bytes // _BYTES_PER_AXIS} "
            "is not divisible by 3 axes"
        )
    if size_bytes == 0:
        return np.empty((0, _AXIS_COUNT), dtype=np.int16)
    mapped = np.memmap(data_path, dtype=np.dtype("<i2"), mode="r")
    return mapped.reshape(-1, _AXIS_COUNT).view(np.ndarray)
