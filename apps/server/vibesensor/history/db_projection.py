"""Decode ``runs`` rows into the records ``HistoryDB`` returns.

A JSON column that cannot be read is logged and treated as absent, so one
damaged run does not take the History page down.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from vibesensor.common.json_types import JsonObject, is_json_object
from vibesensor.common.json_utils import safe_json_loads
from vibesensor.domain.run_status import RunStatus
from vibesensor.history.raw_capture_store import HistoryRawCaptureStore
from vibesensor.history.records import HistoryRunListEntry, StoredHistoryRun
from vibesensor.history.run_lifecycle import derive_run_artifact_lifecycle
from vibesensor.recording.raw_capture import RawCaptureManifest
from vibesensor.recording.run_metadata import run_metadata_from_mapping
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.persisted_analysis import (
    persisted_analysis_from_storage_json_object,
)

LOGGER = logging.getLogger(__name__)


def _json_object(run_id: str, column: str, text: str | None) -> JsonObject | None:
    parsed = safe_json_loads(text, context=f"run {run_id} {column}")
    if is_json_object(parsed):
        return parsed
    if parsed is not None:
        LOGGER.warning(
            "Run %s: %s is a %s, not an object; ignoring it", run_id, column, type(parsed).__name__
        )
    return None


def decode_run_metadata(
    run_id: str, start_time_utc: str, end_time_utc: str | None, metadata_json: str | None
) -> RunMetadata | None:
    """The stored metadata, with the row's times where it lacks them."""
    metadata = _json_object(run_id, "metadata_json", metadata_json)
    if metadata is None:
        return None
    metadata.setdefault("start_time_utc", start_time_utc)
    if end_time_utc:
        metadata.setdefault("end_time_utc", end_time_utc)
    return run_metadata_from_mapping(metadata)


def decode_run_metadata_or_minimal(
    run_id: str, start_time_utc: str, end_time_utc: str | None, metadata_json: str | None
) -> RunMetadata:
    """The stored metadata, or only what the row itself says when it is unreadable."""
    return decode_run_metadata(
        run_id, start_time_utc, end_time_utc, metadata_json
    ) or run_metadata_from_mapping(
        {
            "run_id": run_id,
            "start_time_utc": start_time_utc,
            "end_time_utc": end_time_utc,
            "sensor_model": "unknown",
        }
    )


def decode_raw_capture_manifest(
    run_id: str, manifest_json: str | None
) -> RawCaptureManifest | None:
    manifest = _json_object(run_id, "raw_capture_manifest_json", manifest_json)
    if manifest is None:
        return None
    try:
        return RawCaptureManifest.from_mapping(manifest)
    except ValueError:
        LOGGER.warning("Run %s: unusable raw_capture_manifest_json", run_id, exc_info=True)
        return None


def _decode_analysis(run_id: str, analysis_json: str) -> AnalysisSummary | None:
    analysis = _json_object(run_id, "analysis_json", analysis_json)
    if analysis is None:
        return None
    try:
        return persisted_analysis_from_storage_json_object(analysis)
    except ValueError:
        LOGGER.warning("Run %s: unusable analysis_json", run_id, exc_info=True)
        return None


def _capture_usable(
    store: HistoryRawCaptureStore, run_id: str, manifest: RawCaptureManifest | None
) -> bool:
    """Whether the capture can be loaded: an unreadable manifest is as bad as missing files."""
    return manifest is not None and store.has_run_artifacts(run_id)


def project_run_list_entry(
    row: Sequence[Any],
    *,
    raw_capture_store: HistoryRawCaptureStore,
) -> HistoryRunListEntry:
    (
        run_id,
        status_text,
        start,
        end,
        created,
        error,
        sample_count,
        car_name,
        metadata_json,
        has_analysis,
        analysis_unusable,
        manifest_json,
    ) = row
    status = RunStatus(status_text)
    metadata = decode_run_metadata(run_id, start, end, metadata_json)
    finalize = metadata.raw_capture_finalize if metadata is not None else None
    manifest = decode_raw_capture_manifest(run_id, manifest_json)
    return HistoryRunListEntry(
        run_id=run_id,
        status=status,
        start_time_utc=start,
        end_time_utc=end,
        created_at=created,
        sample_count=sample_count,
        lifecycle=derive_run_artifact_lifecycle(
            status=status,
            has_raw_capture_manifest=manifest_json is not None,
            raw_capture_artifacts_present=_capture_usable(raw_capture_store, run_id, manifest),
            raw_capture_finalize=finalize,
            # The list never loads an analysis: startup cleared every unusable one
            # (``HistoryDB.requeue_outdated_analyses``), or, in a DB opened
            # write-disabled, ``HistoryDB.list_runs`` checked it in SQL.
            has_analysis=bool(has_analysis),
            analysis_corrupt=bool(analysis_unusable),
        ),
        car_name=car_name or None,
        error_message=error or None,
        raw_capture_finalize=finalize,
        raw_sample_count=manifest.total_samples if manifest is not None else None,
        start_time_unverified=metadata is not None and metadata.start_time_unverified,
        interrupted=metadata is not None and metadata.interrupted,
    )


def project_stored_run(
    row: Sequence[Any],
    *,
    raw_capture_store: HistoryRawCaptureStore,
) -> StoredHistoryRun:
    (
        run_id,
        status_text,
        start,
        end,
        metadata_json,
        manifest_json,
        analysis_json,
        error,
        created,
        sample_count,
        analysis_started,
        analysis_completed,
    ) = row
    status = RunStatus(status_text)
    metadata = decode_run_metadata_or_minimal(run_id, start, end, metadata_json)
    manifest = decode_raw_capture_manifest(run_id, manifest_json)
    analysis = _decode_analysis(run_id, analysis_json) if analysis_json else None
    analysis_corrupt = bool(analysis_json) and analysis is None
    return StoredHistoryRun(
        run_id=run_id,
        status=status,
        start_time_utc=start,
        end_time_utc=end,
        metadata=metadata,
        created_at=created,
        sample_count=sample_count,
        lifecycle=derive_run_artifact_lifecycle(
            status=status,
            has_raw_capture_manifest=manifest_json is not None,
            raw_capture_artifacts_present=_capture_usable(raw_capture_store, run_id, manifest),
            raw_capture_finalize=metadata.raw_capture_finalize,
            has_analysis=analysis is not None,
            analysis_corrupt=analysis_corrupt,
        ),
        analysis=analysis,
        raw_capture_manifest=manifest,
        analysis_corrupt=analysis_corrupt,
        error_message=error or None,
        analysis_started_at=analysis_started or None,
        analysis_completed_at=analysis_completed or None,
    )
