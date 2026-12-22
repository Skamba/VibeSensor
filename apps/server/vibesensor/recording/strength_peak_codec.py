"""A sample's peaks as JSON: the stored ``top_peaks`` text and the exported list."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import msgspec

from vibesensor.common.json_types import JsonObject, is_json_array
from vibesensor.common.json_utils import as_float_or_none, safe_json_loads
from vibesensor.common.scalars import float_or, text_or_none
from vibesensor.domain.strength_metrics import StrengthPeak
from vibesensor.recording.sensor_frame import SensorFrameDecodeError

__all__ = ["StoredPeak", "stored_peaks", "strength_peak_payloads"]

# A row keeps at most this many of its stored peaks.
_MAX_STORED_PEAKS = 10


class StoredPeak(msgspec.Struct):
    """One stored peak: ``StrengthPeak``'s fields, quicker to decode by the thousand."""

    hz: float = 0.0
    amp: float = 0.0
    vibration_strength_db: float | None = None
    strength_bucket: str | None = None
    local_floor_amp_g: float | None = None


_DECODER = msgspec.json.Decoder(list[StoredPeak])


def stored_peaks(value: object) -> list[StoredPeak]:
    """The peaks kept of a stored ``top_peaks`` value: the valid ones of its first ten.

    Raises ``SensorFrameDecodeError`` when it is not a JSON list.
    """
    if value is None or value == "":
        return []
    text = str(value)
    try:
        peaks = _DECODER.decode(text)
    except msgspec.DecodeError:
        peaks = _loosely_typed_peaks(text)
    # ``StrengthPeak.is_valid``.
    return [peak for peak in peaks[:_MAX_STORED_PEAKS] if peak.hz > 0.0 and peak.amp > 0.0]


def _loosely_typed_peaks(text: str) -> list[StoredPeak]:
    """The peaks of a list holding null, text or non-finite numbers, or items that are no peak."""
    items = safe_json_loads(text, context="stored top_peaks")
    if not is_json_array(items):
        raise SensorFrameDecodeError("top_peaks is not a JSON list")
    return [
        StoredPeak(
            hz=float_or(item.get("hz")),
            amp=float_or(item.get("amp")),
            vibration_strength_db=as_float_or_none(item.get("vibration_strength_db")),
            strength_bucket=text_or_none(item.get("strength_bucket")),
            local_floor_amp_g=as_float_or_none(item.get("local_floor_amp_g")),
        )
        if isinstance(item, Mapping)
        else StoredPeak()
        for item in items
    ]


def strength_peak_payloads(peaks: Sequence[StrengthPeak]) -> list[JsonObject]:
    """The valid ones of *peaks* as JSON objects, without the fields a peak does not have."""
    payloads: list[JsonObject] = []
    for peak in peaks:
        if not peak.is_valid:
            continue
        payload: JsonObject = {"hz": peak.hz, "amp": peak.amp}
        if peak.vibration_strength_db is not None:
            payload["vibration_strength_db"] = peak.vibration_strength_db
        if peak.strength_bucket is not None:
            payload["strength_bucket"] = peak.strength_bucket
        if peak.local_floor_amp_g is not None:
            payload["local_floor_amp_g"] = peak.local_floor_amp_g
        payloads.append(payload)
    return payloads
