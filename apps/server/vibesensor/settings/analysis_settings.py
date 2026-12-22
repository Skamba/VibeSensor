"""The analysis settings (a car's aspects) outside the domain: read, checked and written."""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from typing import Any, TypedDict, cast

from pydantic import Field

from vibesensor.common.json_types import JsonObject
from vibesensor.common.json_utils import as_float_or_none
from vibesensor.domain.analysis_settings import (
    ANALYSIS_SETTINGS_BOUNDS,
    ANALYSIS_SETTINGS_NON_NEGATIVE_KEYS,
    ANALYSIS_SETTINGS_POSITIVE_REQUIRED_KEYS,
    ANALYSIS_SETTINGS_REFERENCE_KEYS,
    AnalysisSettingsSnapshot,
)
from vibesensor.domain.tire_spec import TireSpeedAxle

__all__ = [
    "AnalysisSettingsPayload",
    "analysis_setting_range",
    "analysis_settings_payload_from_mapping",
    "analysis_settings_snapshot_from_mapping",
    "analysis_settings_snapshot_to_metadata",
    "sanitize_analysis_settings",
]

LOGGER = logging.getLogger(__name__)

_AXLE_KEY = "default_axle_for_speed"
_AXLE_TIRE_KEYS = (
    "front_tire_width_mm",
    "front_tire_aspect_pct",
    "front_rim_in",
    "rear_tire_width_mm",
    "rear_tire_aspect_pct",
    "rear_rim_in",
)
# Car references that are left out of persisted metadata when unknown (0.0).
_OPTIONAL_REFERENCE_KEYS = frozenset({*ANALYSIS_SETTINGS_REFERENCE_KEYS, *_AXLE_TIRE_KEYS})


class AnalysisSettingsPayload(TypedDict, total=False):
    """Structured partial payload for analysis-setting updates and car aspects."""

    tire_width_mm: float
    tire_aspect_pct: float
    rim_in: float
    front_tire_width_mm: float
    front_tire_aspect_pct: float
    front_rim_in: float
    rear_tire_width_mm: float
    rear_tire_aspect_pct: float
    rear_rim_in: float
    default_axle_for_speed: TireSpeedAxle
    # Optional references: absent or null means unknown (a null on a car update clears it).
    final_drive_ratio: float | None
    current_gear_ratio: float | None
    speed_uncertainty_pct: float
    tire_diameter_uncertainty_pct: float
    final_drive_uncertainty_pct: float
    gear_uncertainty_pct: float
    tire_deflection_factor: float


def analysis_settings_payload_from_mapping(
    values: Mapping[str, object],
) -> AnalysisSettingsPayload:
    """Keep the finite numeric settings and a valid speed axle from *values*.

    Keys follow the ``AnalysisSettingsPayload`` field order; anything else is dropped.
    """
    payload: dict[str, float | str] = {}
    for key in AnalysisSettingsPayload.__annotations__:
        value = values.get(key)
        if key == _AXLE_KEY:
            if value in ("front", "rear", "average"):
                payload[key] = value
        elif (number := as_float_or_none(value)) is not None:
            payload[key] = number
    return cast(AnalysisSettingsPayload, payload)


def analysis_setting_range(key: str, **field_kwargs: Any) -> Any:
    """A request field constraint holding *key* within ``ANALYSIS_SETTINGS_BOUNDS``.

    A request outside the bounds is refused (422, naming the field), not clamped:
    a value the user typed is saved as theirs (``docs/user_journeys.md``).
    ``sanitize_analysis_settings`` still clamps what is loaded from stored settings.
    """
    lower, upper = ANALYSIS_SETTINGS_BOUNDS[key]
    return Field(ge=lower, le=upper, **field_kwargs)


def sanitize_analysis_settings(payload: Mapping[str, object]) -> AnalysisSettingsPayload:
    """The valid settings in *payload*; invalid, absent and null ones are left out.

    Values outside ``ANALYSIS_SETTINGS_BOUNDS`` are clamped: this reads stored
    settings, which may predate a bound. Requests are refused out of range before
    they get here (``analysis_setting_range``).
    """

    out: dict[str, object] = {}
    for key, value in analysis_settings_payload_from_mapping(payload).items():
        if isinstance(value, float):
            if (key in ANALYSIS_SETTINGS_POSITIVE_REQUIRED_KEYS and value <= 0) or (
                key in ANALYSIS_SETTINGS_NON_NEGATIVE_KEYS and value < 0
            ):
                continue
            lower, upper = ANALYSIS_SETTINGS_BOUNDS[key]
            clamped = min(max(value, lower), upper)
            if clamped != value:
                LOGGER.info("Clamped analysis setting %s from %r to %r", key, value, clamped)
            value = clamped
        out[key] = value
    dropped = [
        key
        for key in AnalysisSettingsPayload.__annotations__
        if payload.get(key) is not None and key not in out
    ]
    if dropped:
        LOGGER.warning("Dropped invalid analysis settings: %s", dropped)
    return cast(AnalysisSettingsPayload, out)


def analysis_settings_snapshot_from_mapping(payload: object) -> AnalysisSettingsSnapshot:
    """The snapshot of *payload*; missing or unusable values take the snapshot field defaults."""

    if not isinstance(payload, Mapping):
        return AnalysisSettingsSnapshot()
    values = analysis_settings_payload_from_mapping(payload)
    return AnalysisSettingsSnapshot(**cast(dict[str, Any], values))


def analysis_settings_snapshot_to_metadata(snapshot: AnalysisSettingsSnapshot) -> JsonObject:
    """Project a typed snapshot into the canonical persisted metadata shape."""

    metadata: JsonObject = {}
    # Payload field order keeps persisted metadata keys in their historical order.
    for key in AnalysisSettingsPayload.__annotations__:
        value = getattr(snapshot, key)
        if key == _AXLE_KEY:
            if any(getattr(snapshot, tire_key) > 0.0 for tire_key in _AXLE_TIRE_KEYS):
                metadata[key] = value
        elif math.isfinite(value) and not (key in _OPTIONAL_REFERENCE_KEYS and value <= 0.0):
            metadata[key] = value
    return metadata
