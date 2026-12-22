"""Typed persistence-side history record objects."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from vibesensor.common.json_types import JsonObject
from vibesensor.domain.run_status import RunStatus
from vibesensor.history.run_lifecycle import RunArtifactLifecycle
from vibesensor.recording.raw_capture import RawCaptureManifest
from vibesensor.recording.run_schema import RunMetadata, RunRawCaptureFinalize
from vibesensor.summary.persisted_analysis import PersistedAnalysis

__all__ = [
    "ArtifactAvailabilityState",
    "AnalyzingRunHealth",
    "HistoryRunListEntry",
    "RunDeleteRefusal",
    "StoredHistoryRun",
    "artifact_states_json",
]

type ArtifactAvailabilityState = Literal[
    "not_recorded", "pending", "available", "missing", "degraded"
]

# Why ``HistoryDB.delete_run_if_safe`` kept a run: none stored, still recording
# (``active``), or still being analyzed.
type RunDeleteRefusal = Literal["not_found", "active", "analyzing"]


@dataclass(frozen=True, slots=True)
class HistoryRunListEntry:
    """One run in ``HistoryDB.list_runs()``."""

    run_id: str
    status: RunStatus
    start_time_utc: str
    end_time_utc: str | None
    created_at: str
    # Stored analysis-window rows (``samples_v2``), not accelerometer samples.
    sample_count: int
    lifecycle: RunArtifactLifecycle
    car_name: str | None = None
    error_message: str | None = None
    raw_capture_finalize: RunRawCaptureFinalize | None = None
    # Accelerometer samples in the raw capture (all sensors); None without one.
    raw_sample_count: int | None = None
    start_time_unverified: bool = False
    interrupted: bool = False

    def to_json_object(self) -> JsonObject:
        payload: JsonObject = {
            "run_id": self.run_id,
            "status": self.status.value,
            "start_time_utc": self.start_time_utc,
            "end_time_utc": self.end_time_utc,
            "created_at": self.created_at,
            "raw_sample_count": self.raw_sample_count,
            **artifact_states_json(self.lifecycle, self.raw_capture_finalize),
        }
        if self.start_time_unverified:
            payload["start_time_unverified"] = True
        if self.interrupted:
            payload["interrupted"] = True
        if self.car_name is not None:
            payload["car_name"] = self.car_name
        if self.error_message is not None:
            payload["error_message"] = self.error_message
        return payload


@dataclass(frozen=True, slots=True)
class StoredHistoryRun:
    """One run with its metadata and analysis, from ``HistoryDB.get_run()``."""

    run_id: str
    status: RunStatus
    start_time_utc: str
    end_time_utc: str | None
    metadata: RunMetadata
    created_at: str
    sample_count: int
    lifecycle: RunArtifactLifecycle
    analysis: PersistedAnalysis | None = None
    raw_capture_manifest: RawCaptureManifest | None = None
    analysis_corrupt: bool = False
    error_message: str | None = None
    analysis_started_at: str | None = None
    analysis_completed_at: str | None = None


@dataclass(frozen=True, slots=True)
class AnalyzingRunHealth:
    """How many runs wait for their analysis, and for how long the oldest has."""

    analyzing_run_count: int
    analyzing_oldest_age_s: float | None


def artifact_states_json(
    lifecycle: RunArtifactLifecycle, raw_capture_finalize: RunRawCaptureFinalize | None
) -> JsonObject:
    """A run's lifecycle and raw-capture state as every History response carries them."""
    raw_capture = lifecycle.raw_capture
    payload: JsonObject = {
        "lifecycle": lifecycle.to_json_object(),
        "artifact_availability": {
            "raw_capture": "available" if raw_capture == "ready" else raw_capture
        },
    }
    if raw_capture_finalize is not None:
        payload["raw_capture_finalize"] = raw_capture_finalize.to_json_object()
    return payload
