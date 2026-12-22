"""The allowed ranges of the analysis settings, for requests and for stored values."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, cast

from pydantic import Field

from vibesensor.domain.analysis_settings import (
    ANALYSIS_SETTINGS_BOUNDS,
    ANALYSIS_SETTINGS_DEFAULTS,
    ANALYSIS_SETTINGS_NON_NEGATIVE_KEYS,
    ANALYSIS_SETTINGS_POSITIVE_REQUIRED_KEYS,
    ANALYSIS_SETTINGS_REFERENCE_KEYS,
)
from vibesensor.settings.settings_types import (
    AnalysisSettingsPayload,
    analysis_settings_payload_from_mapping,
)

LOGGER = logging.getLogger(__name__)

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
