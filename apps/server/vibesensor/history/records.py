"""Typed persistence-side history record objects."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast

from vibesensor.common.json_types import JsonObject
from vibesensor.domain.run_status import RunStatus
from vibesensor.history.run_lifecycle import RunArtifactLifecycle
from vibesensor.recording.raw_capture import RawCaptureManifest
from vibesensor.recording.run_metadata import run_metadata_to_json_object
from vibesensor.recording.run_schema import RunMetadata, RunRawCaptureFinalize
from vibesensor.summary.persisted_analysis import PersistedAnalysis

__all__ = [
    "ArtifactAvailabilityState",
    "AnalyzingRunHealth",
    "HistoryArtifactAvailability",
    "HistoryRunListEntry",
    "RunDeleteRefusal",
    "StoredHistoryRun",
]

type ArtifactAvailabilityState = Literal[
    "not_recorded", "pending", "available", "missing", "degraded"
]

# Why ``HistoryDB.delete_run_if_safe`` kept a run: none stored, still recording
# (``active``), or still being analyzed.
type RunDeleteRefusal = Literal["not_found", "active", "analyzing"]


@dataclass(frozen=True, slots=True)
class HistoryArtifactAvailability:
    """Explicit persisted-artifact availability state projected to history consumers."""

    raw_capture: ArtifactAvailabilityState = "not_recorded"

    def to_json_object(self) -> JsonObject:
        return {
            "raw_capture": self.raw_capture,
        }


@dataclass(frozen=True, slots=True)
class HistoryRunListEntry:
    """Typed summary row returned by ``HistoryDB.list_runs()``."""

    run_id: str
    status: RunStatus
    start_time_utc: str
    end_time_utc: str | None
    created_at: str
    # Stored analysis-window rows (``samples_v2``), not accelerometer samples.
    sample_count: int
    car_name: str | None = None
    error_message: str | None = None
    lifecycle: RunArtifactLifecycle | None = None
    artifact_availability: HistoryArtifactAvailability | None = None
    raw_capture_finalize: RunRawCaptureFinalize | None = None
    # Accelerometer samples in the raw capture (all sensors); None without one.
    raw_sample_count: int | None = None
    start_time_unverified: bool = False
    interrupted: bool = False

    def to_json_object(self) -> JsonObject:
        """Serialize the list-entry record into a JSON-safe persistence payload."""
        payload: JsonObject = {
            "run_id": self.run_id,
            "status": self.status.value,
            "start_time_utc": self.start_time_utc,
            "end_time_utc": self.end_time_utc,
            "created_at": self.created_at,
            "raw_sample_count": self.raw_sample_count,
        }
        if self.start_time_unverified:
            payload["start_time_unverified"] = True
        if self.interrupted:
            payload["interrupted"] = True
        if self.car_name is not None:
            payload["car_name"] = self.car_name
        if self.error_message is not None:
            payload["error_message"] = self.error_message
        if self.lifecycle is not None:
            payload["lifecycle"] = self.lifecycle.to_json_object()
        if self.artifact_availability is not None:
            payload["artifact_availability"] = self.artifact_availability.to_json_object()
        if self.raw_capture_finalize is not None:
            payload["raw_capture_finalize"] = self.raw_capture_finalize.to_json_object()
        return payload


@dataclass(frozen=True, slots=True)
class StoredHistoryRun:
    """Typed full run record returned by ``HistoryDB.get_run()``."""

    run_id: str
    status: RunStatus
    start_time_utc: str
    end_time_utc: str | None
    metadata: RunMetadata
    created_at: str
    sample_count: int
    analysis: PersistedAnalysis | None = None
    raw_capture_manifest: RawCaptureManifest | None = None
    lifecycle: RunArtifactLifecycle | None = None
    artifact_availability: HistoryArtifactAvailability | None = None
    raw_capture_finalize: RunRawCaptureFinalize | None = None
    analysis_corrupt: bool = False
    error_message: str | None = None
    analysis_started_at: str | None = None
    analysis_completed_at: str | None = None

    def to_json_object(self) -> JsonObject:
        """Serialize the full stored-run record into a JSON-safe payload."""
        payload: JsonObject = {
            "run_id": self.run_id,
            "status": self.status.value,
            "start_time_utc": self.start_time_utc,
            "end_time_utc": self.end_time_utc,
            "metadata": run_metadata_to_json_object(self.metadata),
            "created_at": self.created_at,
            "sample_count": self.sample_count,
        }
        if self.analysis is not None:
            payload["analysis"] = cast(JsonObject, dict(self.analysis.payload))
        if self.raw_capture_manifest is not None:
            payload["raw_capture_manifest"] = self.raw_capture_manifest.to_json_object()
        if self.lifecycle is not None:
            payload["lifecycle"] = self.lifecycle.to_json_object()
        if self.artifact_availability is not None:
            payload["artifact_availability"] = self.artifact_availability.to_json_object()
        if self.raw_capture_finalize is not None:
            payload["raw_capture_finalize"] = self.raw_capture_finalize.to_json_object()
        if self.analysis_corrupt:
            payload["analysis_corrupt"] = True
        if self.error_message is not None:
            payload["error_message"] = self.error_message
        if self.analysis_started_at is not None:
            payload["analysis_started_at"] = self.analysis_started_at
        if self.analysis_completed_at is not None:
            payload["analysis_completed_at"] = self.analysis_completed_at
        return payload


@dataclass(frozen=True, slots=True)
class AnalyzingRunHealth:
    """Typed analyzer-health snapshot returned by ``HistoryDB``."""

    analyzing_run_count: int
    analyzing_oldest_age_s: float | None
    analyzing_oldest_started_at: str | None = None

    def to_json_object(self) -> JsonObject:
        """Serialize the analyzer-health snapshot into a JSON-safe payload."""
        payload: JsonObject = {
            "analyzing_run_count": self.analyzing_run_count,
            "analyzing_oldest_age_s": self.analyzing_oldest_age_s,
        }
        if self.analyzing_oldest_started_at is not None:
            payload["analyzing_oldest_started_at"] = self.analyzing_oldest_started_at
        return payload
