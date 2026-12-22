"""Recording control endpoints – start/stop logging, status."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from fastapi import APIRouter

from vibesensor.web.models.recording import (
    GuidedPhaseRequest,
    RecordingStatusResponse,
)

if TYPE_CHECKING:
    from vibesensor.recording.recorder import RunRecorder
    from vibesensor.recording.status_reporting import RunRecorderStatusSnapshot

__all__ = ["create_recording_routes"]


def _recording_status_response(snapshot: RunRecorderStatusSnapshot) -> RecordingStatusResponse:
    return RecordingStatusResponse.model_validate(snapshot, from_attributes=True)


def create_recording_routes(
    run_recorder: RunRecorder,
) -> APIRouter:
    """Create and return the run-recording / logging API routes."""
    router = APIRouter(tags=["recording"])

    @router.get("/api/recording/status", response_model=RecordingStatusResponse)
    async def get_logging_status() -> RecordingStatusResponse:
        """Return the current recording state, counters, and last completed run details."""
        return _recording_status_response(await asyncio.to_thread(run_recorder.status))

    @router.post("/api/recording/start", response_model=RecordingStatusResponse)
    async def start_logging() -> RecordingStatusResponse:
        """Start recording a new run and return the updated recorder status snapshot."""
        return _recording_status_response(await asyncio.to_thread(run_recorder.start_recording))

    @router.post("/api/recording/stop", response_model=RecordingStatusResponse)
    async def stop_logging() -> RecordingStatusResponse:
        """Stop the active recording and return the updated recorder status snapshot."""
        return _recording_status_response(await asyncio.to_thread(run_recorder.stop_recording))

    @router.post("/api/recording/guided-phase", response_model=RecordingStatusResponse)
    async def mark_guided_phase(body: GuidedPhaseRequest) -> RecordingStatusResponse:
        """Mark the guided test-drive step (sweep, hold, neutral coast-down, brake) starting now."""
        return _recording_status_response(
            await asyncio.to_thread(run_recorder.mark_guided_phase, body.phase)
        )

    return router
