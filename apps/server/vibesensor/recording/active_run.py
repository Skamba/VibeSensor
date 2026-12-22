"""One recording run while it is in memory: from its start until the next run starts."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Literal

from vibesensor.common.time_utils import parse_iso8601, utc_now_iso
from vibesensor.domain.run_context import RunContextSnapshot
from vibesensor.recording.guided_brake_stops import GuidedBrakeStops
from vibesensor.recording.raw_capture_writer import RawCaptureFinalizeResult
from vibesensor.recording.run_schema import (
    GuidedPhaseName,
    RunGuidedPhase,
    RunSensorMetadata,
    RunStartClock,
)

__all__ = [
    "ActiveRun",
    "AutoStopReason",
    "RecordingStopReason",
    "RunWriteState",
]

type AutoStopReason = Literal["no_data_timeout", "max_duration"]
type RecordingStopReason = Literal[
    "manual", "restart", "shutdown", "no_data_timeout", "max_duration"
]


@dataclass(slots=True)
class RunWriteState:
    """How far a run got into the history DB."""

    created: bool = False
    create_failures: int = 0
    retry_cycles: int = 0
    retry_after_mono_s: float = 0.0
    samples_written: int = 0
    samples_dropped: int = 0


@dataclass(slots=True, kw_only=True)
class ActiveRun:
    """What the recorder knows about a run; it is recording until ``stop_reason`` is set.

    The recorder keeps the stopped run until the next one starts, for the status.
    """

    run_id: str
    start_time_utc: str
    start_mono_s: float
    context: RunContextSnapshot
    """The analysis settings and car at the start; a change mid-run is the next run's."""
    clock_trusted: bool = True
    """Whether the Pi clock was set (by NTP or a browser) when the run started."""
    boot_id: str | None = None
    sensors: dict[str, RunSensorMetadata] = field(default_factory=dict)
    """Each sensor's name and location, fixed when the run first sees it."""
    frames_at_start: int = 0
    queue_drops_at_start: dict[str, int] = field(default_factory=dict)
    writes: RunWriteState = field(default_factory=RunWriteState)
    guided_phases: list[RunGuidedPhase] = field(default_factory=list)
    brake_stops: GuidedBrakeStops = field(default_factory=GuidedBrakeStops)
    raw_capture: RawCaptureFinalizeResult | None = None
    stop_reason: RecordingStopReason | None = None
    frames_seen: int = field(init=False)
    last_data_mono_s: float = field(init=False)

    def __post_init__(self) -> None:
        self.frames_seen = self.frames_at_start
        self.last_data_mono_s = self.start_mono_s

    @property
    def recording(self) -> bool:
        return self.stop_reason is None

    # -- sensor data and automatic stop --------------------------------------

    def note_frames(self, total: int, now_mono_s: float) -> None:
        """Take the connected sensors' frame total; only a growing one is new data.

        It shrinks when a silent sensor drops out of the live set, which must not
        restart the no-data timer.
        """
        if total > self.frames_seen:
            self.last_data_mono_s = now_mono_s
        self.frames_seen = total

    def has_unsaved_frames(self, total: int) -> bool:
        """Whether frames came in since the last rows (since the start before any)."""
        return total > (self.frames_seen if self.writes.created else self.frames_at_start)

    def auto_stop_reason(
        self, now_mono_s: float, *, no_data_timeout_s: float, max_duration_s: float
    ) -> AutoStopReason | None:
        if now_mono_s - self.start_mono_s >= max_duration_s:
            return "max_duration"
        if now_mono_s - self.last_data_mono_s >= no_data_timeout_s:
            return "no_data_timeout"
        return None

    # -- guided test drive ---------------------------------------------------

    def mark_guided_phase(self, phase: GuidedPhaseName | None, now_mono_s: float) -> None:
        """Close the open guided test-drive step and start *phase* (``None`` ends the test)."""
        t_s = now_mono_s - self.start_mono_s
        if self.guided_phase is not None:
            self.guided_phases[-1] = replace(self.guided_phases[-1], end_t_s=t_s)
        if phase is not None:
            self.guided_phases.append(RunGuidedPhase(phase=phase, start_t_s=t_s))

    @property
    def guided_phase(self) -> GuidedPhaseName | None:
        """The guided step the driver is in now."""
        if self.guided_phases and self.guided_phases[-1].end_t_s is None:
            return self.guided_phases[-1].phase
        return None

    @property
    def guided_phases_completed(self) -> tuple[GuidedPhaseName, ...]:
        """The distinct guided steps the driver finished, in the order first finished."""
        return tuple(
            dict.fromkeys(step.phase for step in self.guided_phases if step.end_t_s is not None)
        )

    def observe_speed(self, t_s: float, speed_kmh: float) -> None:
        """Take the speed the run stores at *t_s*; the guided brake step counts its stops."""
        if self.guided_phase == "brake":
            self.brake_stops.observe(t_s, speed_kmh)

    # -- wall-clock times ----------------------------------------------------

    @property
    def unverified_start_clock(self) -> RunStartClock | None:
        """Where an unverified run started on the monotonic clock, to correct it later."""
        if self.clock_trusted or self.boot_id is None:
            return None
        return RunStartClock(boot_id=self.boot_id, monotonic_s=self.start_mono_s)

    def end_time_utc(self, now_mono_s: float) -> str:
        """The run's end, on the clock its start was stamped with.

        An unverified run ends at its start plus the monotonic time since, so an NTP
        step during the run cannot stretch or shrink it, and a later correction
        shifts start and end alike. A trusted start's end is the wall clock now.
        """
        start = parse_iso8601(self.start_time_utc)
        if self.clock_trusted or start is None:
            return utc_now_iso()
        return (start + timedelta(seconds=now_mono_s - self.start_mono_s)).isoformat()
