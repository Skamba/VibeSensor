"""Sample records for tests, given as mappings."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from vibesensor.recording.sensor_frame import SensorFrame
from vibesensor.recording.sensor_frame_fields import (
    SENSOR_FRAME_FIELD_NAMES,
    sensor_frames_from_rows,
)

__all__ = ["sensor_frame_from_mapping"]


def sensor_frame_from_mapping(record: Mapping[str, object]) -> SensorFrame:
    """The frame a stored row with *record*'s fields gives; the other fields are empty."""
    row = [record.get(name) for name in SENSOR_FRAME_FIELD_NAMES]
    peaks = record.get("top_peaks")
    row[-1] = json.dumps(list(peaks)) if isinstance(peaks, Sequence) else None
    return sensor_frames_from_rows([row])[0]
