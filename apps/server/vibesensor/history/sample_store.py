"""Sample serialisation helpers for the ``samples_v2`` table.

Pure functions and schema constants that convert between canonical
:class:`~vibesensor.recording.sensor_frame.SensorFrame` objects and flat
SQLite row tuples. Extracted from :mod:`vibesensor.history.history_db`
to keep the schema-specific column definitions and conversion logic in one place.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import cast

import numpy as np
import numpy.typing as npt

from vibesensor.recording.sample_columns import SAMPLE_COLUMN_FIELDS
from vibesensor.recording.sample_peaks import SamplePeaks
from vibesensor.recording.sensor_frame import SensorFrame, SensorFrameDecodeError
from vibesensor.recording.sensor_frame_fields import (
    SENSOR_FRAME_FIELD_NAMES,
    decode_columns,
    sensor_frame_to_row,
    sensor_frames_from_rows,
)
from vibesensor.recording.strength_peak_codec import StoredPeak, stored_peaks

LOGGER = logging.getLogger(__name__)


# -- Schema column definitions ------------------------------------------------

# The columns keep their stored "client" names: the history DB has no
# migrations, and a schema change would move it aside.
_STORED_COLUMN_OF: dict[str, str] = {"sensor_id": "client_id", "sensor_name": "client_name"}


def _stored_columns(field_names: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(_STORED_COLUMN_OF.get(name, name) for name in field_names)


_V2_COLUMNS: tuple[str, ...] = _stored_columns(SENSOR_FRAME_FIELD_NAMES)

V2_INSERT_SQL: str = (
    f"INSERT INTO samples_v2 ({', '.join(_V2_COLUMNS)}) "
    f"VALUES ({', '.join('?' * len(_V2_COLUMNS))})"
)

_V2_SELECT_COLS: tuple[str, ...] = ("id",) + _V2_COLUMNS
V2_SELECT_SQL_COLS: str = ", ".join(_V2_SELECT_COLS)
# The columns the post-stop analysis reads of a row (``SampleColumns``).
SAMPLE_COLUMNS_SELECT_SQL_COLS: str = ", ".join(("id", *_stored_columns(SAMPLE_COLUMN_FIELDS)))

# -- Row conversion -----------------------------------------------------------


def sample_to_v2_row(run_id: str, item: SensorFrame) -> tuple[object, ...]:
    """Convert a typed SensorFrame to a row tuple for ``samples_v2``."""
    row = sensor_frame_to_row(item)
    return (run_id, *row[1:])


def _decode_skipping_corrupt_rows[T](
    rows: Sequence[Sequence[object]],
    decode: Callable[[Sequence[Sequence[object]]], T],
) -> tuple[T, list[object], list[object]]:
    """*decode* the rows, which start with their id; a corrupt one is skipped and logged.

    Returns the result, the ids of the rows in it and the ids of those skipped.
    """
    try:
        return decode(rows), [row[0] for row in rows], []
    except SensorFrameDecodeError:
        pass
    intact: list[Sequence[object]] = []
    skipped: list[object] = []
    for row in rows:
        try:
            decode([row])
        except SensorFrameDecodeError as exc:
            LOGGER.warning("Skipping corrupt v2 sample row id=%s: %s", row[0], exc)
            skipped.append(row[0])
        else:
            intact.append(row)
    return decode(intact), [row[0] for row in intact], skipped


def v2_rows_to_sensor_frames(
    rows: Sequence[tuple[object, ...]],
) -> tuple[list[SensorFrame], list[object]]:
    """Decode ``samples_v2`` rows in order; returns the frames and the ids of the corrupt rows."""
    frames, _decoded_ids, skipped_ids = _decode_skipping_corrupt_rows(
        rows, lambda rows: sensor_frames_from_rows([row[1:] for row in rows])
    )
    return frames, skipped_ids


def sample_column_rows_to_values(
    rows: Sequence[tuple[object, ...]],
) -> tuple[list[list[object]], list[int]]:
    """Decode ``SAMPLE_COLUMNS_SELECT_SQL_COLS`` rows in order, without the corrupt ones.

    Returns each ``SAMPLE_COLUMN_FIELDS`` field's values and the ids of the rows decoded.
    """
    columns, decoded_ids, _skipped_ids = _decode_skipping_corrupt_rows(
        rows, lambda rows: decode_columns(SAMPLE_COLUMN_FIELDS, [row[1:] for row in rows])
    )
    return list(columns.values()), cast("list[int]", decoded_ids)


def v2_peak_rows_to_sample_peaks(rows: Sequence[tuple[object, object]]) -> SamplePeaks:
    """Decode ``(id, top_peaks)`` rows' peaks in order; a corrupt row is logged and has none."""
    counts: list[int] = []
    kept: list[StoredPeak] = []
    for row_id, value in rows:
        try:
            peaks = stored_peaks(value)
        except SensorFrameDecodeError as exc:
            LOGGER.warning("Skipping corrupt v2 sample peaks row id=%s: %s", row_id, exc)
            peaks = []
        counts.append(len(peaks))
        kept.extend(peaks)
    return SamplePeaks.of_peaks(
        np.repeat(np.arange(len(rows)), counts),
        [peak.hz for peak in kept],
        [peak.amp for peak in kept],
        [math.nan if peak.local_floor_amp_g is None else peak.local_floor_amp_g for peak in kept],
        len(rows),
    )


# -- Light per-row projection ---------------------------------------------------

SELECTION_SELECT_SQL_COLS: str = "id, t_s, vibration_strength_db, strength_peak_amp_g, top_peaks"

type Float64Array = npt.NDArray[np.float64]
type Int64Array = npt.NDArray[np.int64]


@dataclass(frozen=True, slots=True, eq=False)
class SampleSelectionColumns:
    """A few decoded columns per ``samples_v2`` row, in id order, for picking rows to load.

    Missing values are NaN. ``top_peak_amp_g`` is the largest valid ``top_peaks``
    amplitude.
    """

    row_id: Int64Array
    t_s: Float64Array
    vibration_strength_db: Float64Array
    strength_peak_amp_g: Float64Array
    top_peak_amp_g: Float64Array

    def __len__(self) -> int:
        return int(self.row_id.shape[0])

    @classmethod
    def from_rows(
        cls, rows: Sequence[tuple[int, float, float, float, float]]
    ) -> SampleSelectionColumns:
        values = np.array(rows, dtype=np.float64).reshape(-1, 5)
        return cls(
            row_id=np.array([row[0] for row in rows], dtype=np.int64),
            t_s=values[:, 1].copy(),
            vibration_strength_db=values[:, 2].copy(),
            strength_peak_amp_g=values[:, 3].copy(),
            top_peak_amp_g=values[:, 4].copy(),
        )

    @classmethod
    def concatenate(cls, parts: Sequence[SampleSelectionColumns]) -> SampleSelectionColumns:
        if not parts:
            return cls.from_rows([])
        return cls(
            row_id=np.concatenate([part.row_id for part in parts]),
            t_s=np.concatenate([part.t_s for part in parts]),
            vibration_strength_db=np.concatenate([part.vibration_strength_db for part in parts]),
            strength_peak_amp_g=np.concatenate([part.strength_peak_amp_g for part in parts]),
            top_peak_amp_g=np.concatenate([part.top_peak_amp_g for part in parts]),
        )


def selection_columns_from_rows(
    rows: Sequence[Sequence[object]],
) -> tuple[SampleSelectionColumns, int]:
    """Decode ``SELECTION_SELECT_SQL_COLS`` rows; returns the columns and the corrupt-row count."""
    columns, _decoded_ids, skipped_ids = _decode_skipping_corrupt_rows(rows, _selection_columns)
    return columns, len(skipped_ids)


def _selection_columns(rows: Sequence[Sequence[object]]) -> SampleSelectionColumns:
    floats = decode_columns(
        ("t_s", "vibration_strength_db", "strength_peak_amp_g"), [row[1:4] for row in rows]
    )
    # NaN where None.
    return SampleSelectionColumns(
        row_id=np.array([row[0] for row in rows], dtype=np.int64),
        top_peak_amp_g=np.array(
            [max((peak.amp for peak in stored_peaks(row[4])), default=None) for row in rows],
            dtype=np.float64,
        ),
        **{name: np.array(values, dtype=np.float64) for name, values in floats.items()},
    )
