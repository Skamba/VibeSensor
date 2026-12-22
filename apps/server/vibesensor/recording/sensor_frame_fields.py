"""``SensorFrame``'s stored fields: decoding their columns, and a frame as a row or JSON."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import fields
from typing import Any, cast

from vibesensor.common.json_types import JsonObject
from vibesensor.common.json_utils import safe_json_dumps
from vibesensor.common.scalars import text_or_none
from vibesensor.domain.strength_metrics import StrengthPeak
from vibesensor.recording.sensor_frame import SensorFrame, SensorFrameDecodeError
from vibesensor.recording.strength_peak_codec import stored_peaks, strength_peak_payloads

__all__ = [
    "SENSOR_FRAME_FIELD_NAMES",
    "decode_columns",
    "sensor_frame_to_json_object",
    "sensor_frame_to_row",
    "sensor_frames_from_rows",
]

_INF = math.inf


# Each decodes one stored column's values. The type a column is written with
# passes straight through; another one is coerced, or raises
# ``SensorFrameDecodeError`` naming the field.


def _texts(values: Sequence[object], _field: str) -> list[str]:
    return [str(value or "") for value in values]


def _optional_texts(values: Sequence[object], _field: str) -> list[str | None]:
    return [None if value is None or value == "" else str(value) for value in values]


def _floats(values: Sequence[object], field: str) -> list[float | None]:
    return [
        value
        if value is None or (type(value) is float and -_INF < value < _INF)
        else _number(value, field)
        for value in values
    ]


def _ints(values: Sequence[object], field: str) -> list[int | None]:
    return [
        value if value is None or type(value) is int else _whole_number(value, field)
        for value in values
    ]


def _counts(values: Sequence[object], field: str) -> list[int]:
    return [value or 0 for value in _ints(values, field)]


def _flags(values: Sequence[object], field: str) -> list[bool | None]:
    return [None if value is None else value != 0 for value in _ints(values, field)]


def _peaks(values: Sequence[object], _field: str) -> list[tuple[StrengthPeak, ...]]:
    return [
        tuple(
            StrengthPeak(
                hz=peak.hz,
                amp=peak.amp,
                vibration_strength_db=peak.vibration_strength_db,
                strength_bucket=text_or_none(peak.strength_bucket),
                local_floor_amp_g=peak.local_floor_amp_g,
            )
            for peak in stored_peaks(value)
        )
        for value in values
    ]


def _number(value: object, field: str) -> float | None:
    """A stored number that is no plain finite float; None when empty or not finite."""
    if value == "":
        return None
    try:
        number = float(cast("str", value))
    except (TypeError, ValueError) as exc:
        raise SensorFrameDecodeError(f"{field} is not a number: {value!r}") from exc
    return number if math.isfinite(number) else None


def _whole_number(value: object, field: str) -> int | None:
    number = _number(value, field)
    if number is None:
        return None
    if not number.is_integer():
        raise SensorFrameDecodeError(f"{field} is not a whole number: {value!r}")
    return int(number)


# The stored fields in column order.
_COLUMN_DECODERS: dict[str, Callable[[Sequence[object], str], list[Any]]] = {
    "run_id": _texts,
    "timestamp_utc": _texts,
    "t_s": _floats,
    "analysis_window_start_us": _ints,
    "analysis_window_end_us": _ints,
    "analysis_window_synced": _flags,
    "sensor_id": _texts,
    "sensor_name": _texts,
    "location": _texts,
    "sample_rate_hz": _ints,
    "speed_kmh": _floats,
    "gps_speed_kmh": _floats,
    "speed_source": _texts,
    "engine_rpm": _floats,
    "engine_rpm_source": _texts,
    "gear": _floats,
    "final_drive_ratio": _floats,
    "accel_x_g": _floats,
    "accel_y_g": _floats,
    "accel_z_g": _floats,
    "dominant_freq_hz": _floats,
    "dominant_axis": _texts,
    "vibration_strength_db": _floats,
    "strength_bucket": _optional_texts,
    "strength_peak_amp_g": _floats,
    "strength_floor_amp_g": _floats,
    "frames_dropped_total": _counts,
    "queue_overflow_drops": _counts,
    "top_peaks": _peaks,
}
SENSOR_FRAME_FIELD_NAMES: tuple[str, ...] = tuple(_COLUMN_DECODERS)
# The stored fields in the order ``SensorFrame`` takes them.
_FRAME_ARGUMENTS = tuple(
    field.name for field in fields(SensorFrame) if field.name in _COLUMN_DECODERS
)


def decode_columns(names: Sequence[str], rows: Sequence[Sequence[object]]) -> dict[str, list[Any]]:
    """The values of the fields *names*, in that order the columns of the stored *rows*.

    Raises ``SensorFrameDecodeError`` when a value cannot be read as its field.
    """
    columns = zip(*rows, strict=True) if rows else [()] * len(names)
    return {
        name: _COLUMN_DECODERS[name](values, name)
        for name, values in zip(names, columns, strict=True)
    }


def sensor_frames_from_rows(rows: Sequence[Sequence[object]]) -> list[SensorFrame]:
    """The frames of *rows* of all ``SENSOR_FRAME_FIELD_NAMES`` (see ``decode_columns``)."""
    columns = decode_columns(SENSOR_FRAME_FIELD_NAMES, rows)
    return [
        SensorFrame(*arguments)
        for arguments in zip(*(columns[name] for name in _FRAME_ARGUMENTS), strict=True)
    ]


def sensor_frame_to_row(frame: SensorFrame) -> tuple[object, ...]:
    """*frame*'s values in column order; a float that is not finite is stored as none."""
    peaks = strength_peak_payloads(frame.top_peaks)
    values = (getattr(frame, name) for name in SENSOR_FRAME_FIELD_NAMES[:-1])
    return (
        *(
            None if isinstance(value, float) and not math.isfinite(value) else value
            for value in values
        ),
        safe_json_dumps(peaks) if peaks else None,
    )


def sensor_frame_to_json_object(frame: SensorFrame) -> JsonObject:
    """*frame* as an exported JSON object."""
    payload: dict[str, Any] = {name: getattr(frame, name) for name in SENSOR_FRAME_FIELD_NAMES}
    payload["top_peaks"] = strength_peak_payloads(frame.top_peaks)
    return payload
