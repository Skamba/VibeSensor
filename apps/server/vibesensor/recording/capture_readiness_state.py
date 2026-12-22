"""Rolling state accumulation for live capture-readiness evaluation."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, fields

from vibesensor.domain.capture_readiness import CaptureReadinessPolicy
from vibesensor.recording.capture_readiness_observation import (
    CaptureReadinessObservation,
    CaptureReadinessSensorObservation,
)

__all__ = [
    "CaptureReadinessState",
    "CaptureReadinessStateSnapshot",
    "IntegrityState",
    "SpeedObservation",
]


@dataclass(frozen=True, slots=True)
class SpeedObservation:
    observed_at_mono_s: float
    speed_kmh: float


@dataclass(frozen=True, slots=True)
class IntegrityState:
    """The live sensors' frame counts over the last integrity window."""

    frames_received: int = 0
    frames_dropped: int = 0
    queue_overflow_drops: int = 0
    server_queue_drops: int = 0
    parse_errors: int = 0

    @property
    def loss_events(self) -> dict[str, int]:
        """The counts that name a loss, without those that stayed zero."""
        counts = {
            "frames_dropped": self.frames_dropped,
            "queue_overflow_drops": self.queue_overflow_drops,
            "server_queue_drops": self.server_queue_drops,
            "parse_errors": self.parse_errors,
        }
        return {name: count for name, count in counts.items() if count > 0}

    @property
    def loss_ratio(self) -> float:
        """Share of the window's frames lost.

        Sequence gaps count every frame that never arrived, whatever dropped it
        (the sensor's full send queue, the server's ingest queue, a datagram
        that did not parse), so they alone measure the loss.
        """
        expected = self.frames_received + self.frames_dropped
        return self.frames_dropped / expected if expected > 0 else 0.0


@dataclass(frozen=True, slots=True)
class CaptureReadinessStateSnapshot:
    integrity: IntegrityState
    speed_history: tuple[SpeedObservation, ...]


_COUNTS = tuple(field.name for field in fields(IntegrityState))


class CaptureReadinessState:
    """Keep only the rolling state needed to interpret readiness."""

    def __init__(self, policy: CaptureReadinessPolicy) -> None:
        self._policy = policy
        self._speed_history: deque[SpeedObservation] = deque()
        self._last_sensor_counters: dict[str, CaptureReadinessSensorObservation] = {}
        self._integrity_events: deque[tuple[float, IntegrityState]] = deque()

    def observe(self, observation: CaptureReadinessObservation) -> CaptureReadinessStateSnapshot:
        now_mono = observation.observed_at_mono_s
        return CaptureReadinessStateSnapshot(
            integrity=self._update_integrity_window(observation.active_sensors, now_mono),
            speed_history=self._update_speed_history(
                observation.speed.fresh_live_kmh(self._policy), now_mono
            ),
        )

    def _update_integrity_window(
        self, active_sensors: tuple[CaptureReadinessSensorObservation, ...], now_mono: float
    ) -> IntegrityState:
        """Sum the live sensors' counter increments over the last integrity window."""
        previous = self._last_sensor_counters
        self._last_sensor_counters = {sensor.sensor_id: sensor for sensor in active_sensors}
        increments = [
            (sensor, previous[sensor.sensor_id])
            for sensor in active_sensors
            if sensor.sensor_id in previous
        ]
        # A counter below its previous value is that of a record created anew.
        delta = IntegrityState(
            **{
                name: sum(
                    max(0, getattr(new, name) - getattr(old, name)) for new, old in increments
                )
                for name in _COUNTS
            }
        )

        events = self._integrity_events
        events.append((now_mono, delta))
        while now_mono - events[0][0] >= self._policy.integrity_window_s:
            events.popleft()
        return IntegrityState(
            **{name: sum(getattr(event, name) for _, event in events) for name in _COUNTS}
        )

    def _update_speed_history(
        self, speed_kmh: float | None, now_mono: float
    ) -> tuple[SpeedObservation, ...]:
        """The fast enough live speeds of the last dwell time; any other reading restarts it."""
        history = self._speed_history
        if speed_kmh is None or speed_kmh < self._policy.min_ready_speed_kmh:
            history.clear()
            return ()
        history.append(SpeedObservation(observed_at_mono_s=now_mono, speed_kmh=speed_kmh))
        # Keep the newest reading at least the dwell time old: without it the span
        # stays just short of the dwell, however long the speed holds.
        dwell_s = self._policy.stable_speed_dwell_s
        while len(history) > 1 and now_mono - history[1].observed_at_mono_s >= dwell_s:
            history.popleft()
        return tuple(history)
