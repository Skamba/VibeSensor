"""Driving a ``RunRecorder`` by hand: start a run, record a tick, end its raw capture."""

from __future__ import annotations

from collections.abc import Mapping

from vibesensor.recording.active_run import ActiveRun, AutoStopReason
from vibesensor.recording.raw_capture import RawCaptureLossStats
from vibesensor.recording.raw_capture_writer import RawCaptureFinalizeResult
from vibesensor.recording.recorder import RunRecorder


def record_tick(recorder: RunRecorder) -> AutoStopReason | None:
    """Receive one frame from the first live sensor and flush it, as the recorder's loop does."""
    record = recorder.registry.get(recorder.registry.active_sensor_ids()[0])
    assert record is not None
    record.frames_total += 1
    _run_id, auto_stop_reason = recorder.flush_tick()
    return auto_stop_reason


def started_run(recorder: RunRecorder) -> ActiveRun:
    recorder.start_recording()
    run = recorder._run
    assert run is not None and run.recording
    return run


def started_run_with_sample(recorder: RunRecorder) -> ActiveRun:
    run = started_run(recorder)
    record_tick(recorder)
    return run


class StubRawCapture:
    """A raw capture writer whose finalize ends with *outcome*: a result, or an error to raise."""

    written_sample_count = 0

    def __init__(self, outcome: RawCaptureFinalizeResult | Exception) -> None:
        self.outcome = outcome
        self.sensor_losses: Mapping[str, RawCaptureLossStats] | None = None

    def start_run(self, run_id: str, *, run_start_monotonic_us: int | None = None) -> None:
        pass

    def finalize_run(
        self, *, sensor_losses: Mapping[str, RawCaptureLossStats] | None = None
    ) -> RawCaptureFinalizeResult:
        self.sensor_losses = sensor_losses
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def shutdown(self, timeout_s: float = 5.0) -> bool:
        return True
