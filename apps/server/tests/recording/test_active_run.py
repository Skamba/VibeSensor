from __future__ import annotations

from dataclasses import replace

import pytest

from vibesensor.domain.run_context import RunContextSnapshot
from vibesensor.recording.active_run import ActiveRun, AutoStopReason
from vibesensor.recording.run_schema import MAX_RECORDING_DURATION_S


def _run(*, start_mono_s: float = 0.0, frames_at_start: int = 0) -> ActiveRun:
    return ActiveRun(
        run_id="run-1",
        start_time_utc="2026-01-01T00:00:00Z",
        start_mono_s=start_mono_s,
        context=RunContextSnapshot(),
        frames_at_start=frames_at_start,
    )


def _auto_stop(run: ActiveRun, now_mono_s: float) -> AutoStopReason | None:
    return run.auto_stop_reason(
        now_mono_s, no_data_timeout_s=60.0, max_duration_s=MAX_RECORDING_DURATION_S
    )


def test_unsaved_frames_are_those_since_the_start_until_the_first_rows() -> None:
    run = _run(frames_at_start=10)
    run.note_frames(11, 2.0)
    assert not run.has_unsaved_frames(10)
    # No row was stored yet, so the frames already seen still count.
    assert run.has_unsaved_frames(11)

    run.writes.created = True
    assert not run.has_unsaved_frames(11)
    assert run.has_unsaved_frames(12)


def test_a_run_stops_at_thirty_minutes_even_with_data() -> None:
    run = _run(start_mono_s=10.0)
    run.note_frames(1, 10.0 + 30 * 60 - 1.0)

    assert _auto_stop(run, 10.0 + 30 * 60 - 0.5) is None
    assert _auto_stop(run, 10.0 + 30 * 60) == "max_duration"


def test_a_silent_sensor_counts_toward_the_stop_even_when_it_leaves_the_live_set() -> None:
    """Frames that vanish from the total (sensor no longer live) are not new data."""
    run = _run(frames_at_start=100)
    run.note_frames(110, 1.0)

    # Ten seconds later the registry no longer counts the silent sensor as live.
    run.note_frames(0, 11.0)
    assert run.last_data_mono_s == 1.0
    assert _auto_stop(run, 60.9) is None
    assert _auto_stop(run, 61.0) == "no_data_timeout"

    # The sensor reconnects inside the grace period: recording carries on.
    run.note_frames(120, 45.0)
    assert _auto_stop(run, 61.0) is None


@pytest.mark.parametrize("clock_trusted", [True, False])
def test_a_run_ends_as_long_after_its_start_as_it_lasted(clock_trusted: bool) -> None:
    """Not at the wall clock's now: NTP can step that during the run, which changed its duration."""
    run = replace(_run(), start_mono_s=100.0, clock_trusted=clock_trusted)

    assert run.end_time_utc(110.5) == "2026-01-01T00:00:10.500000+00:00"
