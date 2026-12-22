"""The stored analysis (``runs.analysis_json``) and its storage JSON codec."""

from __future__ import annotations

from typing import cast

from vibesensor.common.json_types import JsonObject
from vibesensor.summary.contracts import AnalysisSummary

PERSISTED_ANALYSIS_SCHEMA_VERSION = 10
STORAGE_SCHEMA_VERSION_KEY = "_schema_version"


def persisted_analysis_from_storage_json_object(payload: JsonObject) -> AnalysisSummary:
    """Build from storage JSON, checking and dropping the schema-version field.

    The result holds *payload*'s values without copying them (a long drive's
    analysis is millions of values), so pass a payload nothing else changes,
    such as one just decoded from storage.
    """
    summary = dict(payload)
    version = summary.pop(STORAGE_SCHEMA_VERSION_KEY, None)
    if version != PERSISTED_ANALYSIS_SCHEMA_VERSION:
        raise ValueError(f"Unsupported persisted analysis schema version: {version!r}")
    return cast("AnalysisSummary", summary)


def persisted_analysis_to_storage_json_object(analysis: AnalysisSummary) -> JsonObject:
    """Return a storage payload with the persisted-analysis schema version attached."""
    # A shallow copy: the storage payload is only serialised, never changed.
    return {
        **cast("JsonObject", analysis),
        STORAGE_SCHEMA_VERSION_KEY: PERSISTED_ANALYSIS_SCHEMA_VERSION,
    }
