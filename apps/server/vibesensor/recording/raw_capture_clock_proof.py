"""Whether a sensor's timestamps can be placed on the server clock right now."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from vibesensor.recording.raw_capture import RawCaptureClockProofState, RawCaptureSensorClockSync

if TYPE_CHECKING:
    from vibesensor.ingest.clock_sync import ClockEstimate
    from vibesensor.ingest.registry import SensorRecord, SensorRegistry

__all__ = ["sensor_clock_proof"]

_MAX_SYNC_AGE_US = 15_000_000
_MAX_SYNC_RTT_US = 50_000


def sensor_clock_proof(registry: SensorRegistry, sensor_id: str) -> RawCaptureSensorClockSync:
    """The sensor's latest clock sync, and why it does or does not place its chunks."""
    now_us = round(time.monotonic() * 1_000_000.0)
    record = registry.get(sensor_id)
    estimate = record.clock.estimate if record is not None else None
    proof_state = _proof_state(record, estimate, now_us)
    return RawCaptureSensorClockSync(
        clock_domain="server_monotonic" if proof_state == "verified" else "unverified",
        proof_state=proof_state,
        observed_monotonic_us=now_us,
        last_sync_monotonic_us=estimate.measured_at_us if estimate else None,
        sync_offset_us=estimate.offset_us if estimate else None,
        sync_rtt_us=estimate.round_trip_us if estimate else None,
        max_sync_age_us=_MAX_SYNC_AGE_US,
        max_sync_rtt_us=_MAX_SYNC_RTT_US,
    )


def _proof_state(
    record: SensorRecord | None, estimate: ClockEstimate | None, now_us: int
) -> RawCaptureClockProofState:
    if record is None:
        return "missing_registry_record"
    if estimate is None:
        return "missing_sync"
    # A sync acknowledged after the proof's clock reading (the ACK, on the event
    # loop, can land while a finalize thread takes the proof) is the freshest there is.
    if now_us - estimate.measured_at_us > _MAX_SYNC_AGE_US:
        return "stale_sync"
    if estimate.round_trip_us > _MAX_SYNC_RTT_US:
        return "high_rtt"
    if record.timing_guard.degraded:
        # Synced, but its stamps fall behind real time or its rate is off
        # (``SensorTimingGuard``): the offset does not make them trustworthy.
        return "timing_unreliable"
    return "verified"
