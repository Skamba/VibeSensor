"""The stored analysis (``runs.analysis_json``) and its storage JSON codec."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import cast

from vibesensor.common.json_types import JsonObject
from vibesensor.summary.contracts import AnalysisSummary

PERSISTED_ANALYSIS_SCHEMA_VERSION = 10
STORAGE_SCHEMA_VERSION_KEY = "_schema_version"


@dataclass(frozen=True, slots=True)
class PersistedAnalysis(Mapping[str, object]):
    """Internal persisted-analysis value object without transport/storage codecs."""

    payload: AnalysisSummary

    def __getitem__(self, key: str) -> object:
        return cast(Mapping[str, object], self.payload)[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.payload)

    def __len__(self) -> int:
        return len(self.payload)

    @property
    def language(self) -> str:
        """Return the persisted language code, or an empty string when absent."""
        value = self.payload.get("lang")
        return value if isinstance(value, str) else ""

    def __eq__(self, other: object) -> bool:
        if isinstance(other, PersistedAnalysis):
            return self.payload == other.payload
        if isinstance(other, dict):
            return self.payload == other
        return False


def persisted_analysis_from_storage_json_object(payload: JsonObject) -> PersistedAnalysis:
    """Build from storage JSON, checking and dropping the schema-version field.

    The result holds *payload*'s values without copying them (a long drive's
    analysis is millions of values), so pass a payload nothing else changes,
    such as one just decoded from storage.
    """
    summary = dict(payload)
    version = summary.pop(STORAGE_SCHEMA_VERSION_KEY, None)
    if version != PERSISTED_ANALYSIS_SCHEMA_VERSION:
        raise ValueError(f"Unsupported persisted analysis schema version: {version!r}")
    return PersistedAnalysis(payload=cast("AnalysisSummary", summary))


def persisted_analysis_to_storage_json_object(model: PersistedAnalysis) -> JsonObject:
    """Return a storage payload with the persisted-analysis schema version attached."""
    # A shallow copy: the storage payload is only serialised, never changed.
    return {
        **cast("JsonObject", model.payload),
        STORAGE_SCHEMA_VERSION_KEY: PERSISTED_ANALYSIS_SCHEMA_VERSION,
    }
