"""Canonical analysis-settings schema and boundary sanitization helpers."""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from typing import Any

from pydantic import Field

from vibesensor.domain._numeric import coerce_float
from vibesensor.domain.analysis_settings import (
    ANALYSIS_SETTINGS_BOUNDS,
    ANALYSIS_SETTINGS_DEFAULTS,
    ANALYSIS_SETTINGS_NON_NEGATIVE_KEYS,
    ANALYSIS_SETTINGS_POSITIVE_REQUIRED_KEYS,
    ANALYSIS_SETTINGS_REFERENCE_KEYS,
)
from vibesensor.settings.settings_types import (
    AnalysisSettingsPayload,
    analysis_settings_axle_from_mapping,
    analysis_settings_payload_from_mapping,
)

LOGGER = logging.getLogger(__name__)

_EXTRA_NUMERIC_FIELDS: tuple[str, ...] = (
    "front_tire_width_mm",
    "front_tire_aspect_pct",
    "front_rim_in",
    "rear_tire_width_mm",
    "rear_tire_aspect_pct",
    "rear_rim_in",
)
ANALYSIS_SETTINGS_NUMERIC_FIELDS: tuple[str, ...] = (
    *ANALYSIS_SETTINGS_REFERENCE_KEYS,
    *ANALYSIS_SETTINGS_DEFAULTS,
)

__all__ = [
    "ANALYSIS_SETTINGS_NUMERIC_FIELDS",
    "analysis_setting_range",
    "sanitize_analysis_settings",
]


def analysis_setting_range(key: str, **field_kwargs: Any) -> Any:
    """A request field constraint holding *key* within ``ANALYSIS_SETTINGS_BOUNDS``.

    A request outside the bounds is refused (422, naming the field), not clamped:
    a value the user typed is saved as theirs (``docs/user_journeys.md``).
    ``sanitize_analysis_settings`` still clamps what is loaded from stored settings.
    """
    lower, upper = ANALYSIS_SETTINGS_BOUNDS[key]
    return Field(ge=lower, le=upper, **field_kwargs)


def sanitize_analysis_settings(payload: Mapping[str, object]) -> AnalysisSettingsPayload:
    """Validate and normalize flat analysis-settings payloads; absent or null keys stay absent.

    Values outside ``ANALYSIS_SETTINGS_BOUNDS`` are clamped: this reads stored
    settings, which may predate a bound. Requests are refused out of range before
    they get here (``analysis_setting_range``).
    """

    allowed = ANALYSIS_SETTINGS_NUMERIC_FIELDS
    out: dict[str, float | str] = {}
    for key in (*allowed, *_EXTRA_NUMERIC_FIELDS):
        raw = payload.get(key)
        if raw is None:
            continue
        try:
            value = coerce_float(raw)
        except (TypeError, ValueError):
            LOGGER.debug("Dropping non-numeric analysis setting %s=%r", key, raw)
            continue
        if not math.isfinite(value):
            LOGGER.debug("Dropping non-finite analysis setting %s=%r", key, raw)
            continue
        if key in ANALYSIS_SETTINGS_POSITIVE_REQUIRED_KEYS and value <= 0:
            LOGGER.debug("Dropping non-positive analysis setting %s=%r", key, value)
            continue
        if key in ANALYSIS_SETTINGS_NON_NEGATIVE_KEYS and value < 0:
            LOGGER.debug("Dropping negative analysis setting %s=%r", key, value)
            continue
        bounds = ANALYSIS_SETTINGS_BOUNDS.get(key)
        if bounds is not None:
            lower, upper = bounds
            if value < lower:
                LOGGER.info("Clamped analysis setting %s from %r to %r", key, value, lower)
                value = lower
            elif value > upper:
                LOGGER.info("Clamped analysis setting %s from %r to %r", key, value, upper)
                value = upper
        out[key] = value
    default_axle_for_speed = analysis_settings_axle_from_mapping(
        payload.get("default_axle_for_speed")
    )
    if default_axle_for_speed is not None:
        out["default_axle_for_speed"] = default_axle_for_speed
    attempted = [key for key in allowed if payload.get(key) is not None]
    attempted.extend(key for key in _EXTRA_NUMERIC_FIELDS if payload.get(key) is not None)
    if payload.get("default_axle_for_speed") is not None:
        attempted.append("default_axle_for_speed")
    if attempted and not out:
        LOGGER.warning(
            "sanitize_analysis_settings: all %d submitted keys were invalid and dropped: %s",
            len(attempted),
            attempted,
        )
    return analysis_settings_payload_from_mapping(out)
