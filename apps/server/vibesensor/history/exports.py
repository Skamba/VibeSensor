"""The ZIP export of a history run: its contents and its streaming."""

from __future__ import annotations

import asyncio
import csv
import io
import shutil
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import IO, TYPE_CHECKING

from vibesensor.common.filenames import safe_filename
from vibesensor.common.json_types import JsonObject
from vibesensor.common.json_utils import json_text_dumps
from vibesensor.common.time_utils import now_in_time_zone, parse_iso8601
from vibesensor.history.helpers import async_require_run
from vibesensor.history.projection import run_details_json
from vibesensor.history.records import StoredHistoryRun
from vibesensor.recording.sensor_frame_fields import sensor_frame_to_json_object

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB
    from vibesensor.recording.sensor_frame import SensorFrame

EXPORT_BATCH_SIZE = 2048
EXPORT_SPOOL_THRESHOLD = 4 * 1024 * 1024
EXPORT_STREAM_CHUNK = 1024 * 1024

EXPORT_CSV_COLUMNS: tuple[str, ...] = (
    "run_id",
    "timestamp_utc",
    "t_s",
    "analysis_window_start_us",
    "analysis_window_end_us",
    "analysis_window_synced",
    "sensor_id",
    "sensor_name",
    "location",
    "sample_rate_hz",
    "speed_kmh",
    "gps_speed_kmh",
    "speed_source",
    "engine_rpm",
    "engine_rpm_source",
    "gear",
    "final_drive_ratio",
    "accel_x_g",
    "accel_y_g",
    "accel_z_g",
    "dominant_freq_hz",
    "dominant_axis",
    "top_peaks",
    "vibration_strength_db",
    "strength_bucket",
    "strength_peak_amp_g",
    "strength_floor_amp_g",
    "frames_dropped_total",
    "queue_overflow_drops",
)

EXPORT_CSV_COLUMN_SET: frozenset[str] = frozenset(EXPORT_CSV_COLUMNS)
CsvCell = str | int | float | None
CsvRow = dict[str, CsvCell]


def flatten_for_csv(row: JsonObject) -> CsvRow:
    """Convert nested/complex values to JSON strings for CSV export."""
    out: CsvRow = {}
    for key, value in row.items():
        if key in EXPORT_CSV_COLUMN_SET:
            out[key] = json_text_dumps(value) if isinstance(value, (dict, list)) else value
    return out


@dataclass
class HistoryExportDownload:
    """Streaming ZIP export with filename and size metadata."""

    filename: str
    file_size: int
    spool: tempfile.SpooledTemporaryFile[bytes]
    chunk_size: int = EXPORT_STREAM_CHUNK

    def iter_bytes(self) -> Iterator[bytes]:
        try:
            while True:
                chunk = self.spool.read(self.chunk_size)
                if not chunk:
                    break
                yield chunk
        finally:
            self.spool.close()


class HistoryExportService:
    """Package a stored run as a ZIP: its analysis windows, raw capture and run document.

    The ZIP is spooled; one that outgrows memory goes next to the database (the
    data directory, not a RAM-backed ``/tmp``). ZIP entry times have no zone, so
    they are the export time in the browser's zone (*time_zone*, else UTC), never
    the Pi's local zone or a file's mtime (which an unset clock may have stamped).
    """

    __slots__ = ("_history_db", "_time_zone")

    def __init__(
        self,
        history_db: HistoryDB,
        *,
        time_zone: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._history_db = history_db
        self._time_zone = time_zone

    async def build_export(self, run_id: str) -> HistoryExportDownload:
        run = await async_require_run(self._history_db, run_id)
        return await asyncio.to_thread(self._build_download, run)

    def _build_download(self, run: StoredHistoryRun) -> HistoryExportDownload:
        name = safe_filename(run.run_id)
        spool: tempfile.SpooledTemporaryFile[bytes] = tempfile.SpooledTemporaryFile(
            max_size=EXPORT_SPOOL_THRESHOLD,
            dir=str(self._history_db.db_path.parent),
        )
        try:
            self._write_archive(spool, run, name)
            file_size = spool.seek(0, io.SEEK_END)
            spool.seek(0)
        except BaseException:
            spool.close()
            raise
        return HistoryExportDownload(filename=f"{name}.zip", file_size=file_size, spool=spool)

    def _write_archive(self, target: IO[bytes], run: StoredHistoryRun, name: str) -> None:
        date_time = now_in_time_zone(self._time_zone()).timetuple()[:6]

        def entry(entry_name: str, file_size: int = 0) -> zipfile.ZipInfo:
            info = zipfile.ZipInfo(entry_name, date_time=date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.file_size = file_size
            return info

        with zipfile.ZipFile(target, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            with archive.open(entry(f"{name}_analysis_windows.csv"), mode="w") as windows_csv:
                sample_count = self._write_windows_csv(windows_csv, run)
            for path in self._history_db.raw_capture_files(run.run_id):
                with (
                    path.open("rb") as source,
                    archive.open(
                        entry(f"raw-capture/{path.name}", path.stat().st_size), mode="w"
                    ) as raw_capture,
                ):
                    shutil.copyfileobj(source, raw_capture)
            archive.writestr(
                entry(f"{name}.json"), run_details_json(run, sample_count=sample_count)
            )

    def _write_windows_csv(self, target: IO[bytes], run: StoredHistoryRun) -> int:
        """Write one row per stored analysis window; return how many."""
        sample_count = 0
        time_base = _sample_time_base(run)
        with io.TextIOWrapper(target, encoding="utf-8", newline="") as csv_text:
            writer = csv.DictWriter(csv_text, fieldnames=EXPORT_CSV_COLUMNS, extrasaction="ignore")
            writer.writeheader()
            for batch in self._history_db.iter_run_samples(
                run.run_id, batch_size=EXPORT_BATCH_SIZE
            ):
                sample_count += len(batch)
                writer.writerows(_csv_row(row, time_base) for row in batch)
        return sample_count


def _sample_time_base(run: StoredHistoryRun) -> datetime | None:
    """The start to re-time a run's sample rows from, when they were stamped on a wrong clock.

    A run that started before the Pi clock was set stamped its rows with that
    clock (or, after an NTP step mid-run, partly with the right one), and a
    correction moves only the run's own times. Start plus each row's ``t_s``
    (monotonic seconds since that start) puts every row on the run's clock.
    ``None`` for a run started on a trusted clock: its rows are right as stored.
    """
    metadata = run.metadata
    if not metadata.start_time_unverified and metadata.start_time_corrected_by_s is None:
        return None
    return parse_iso8601(run.start_time_utc)


def _csv_row(frame: SensorFrame, time_base: datetime | None) -> CsvRow:
    row = flatten_for_csv(sensor_frame_to_json_object(frame))
    if time_base is not None and frame.t_s is not None:
        row["timestamp_utc"] = (time_base + timedelta(seconds=frame.t_s)).isoformat()
    return row
