"""PID requests to the OBD adapter and how often to make them.

Engine RPM is polled as fast as the adapter keeps up with; vehicle speed is
polled alongside it at a lower rate.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from vibesensor.speed.obd.elm327 import (
    Elm327Session,
    ObdTransportError,
    elm_response_has_no_data,
    parse_pid_010c_rpm,
    parse_pid_010d_speed_kmh,
)

__all__ = [
    "ObdPidFailureKind",
    "ObdPidRead",
    "ObdPollPlan",
    "ObdPollResult",
    "ObdPollingCadence",
    "execute_poll_plan",
]

_RPM_INTERVALS_S = (0.05, 0.075, 0.1, 0.15, 0.2, 0.3, 0.5, 0.75)
"""RPM poll intervals, fastest first: a failed or slow poll moves one step down."""
_STABLE_POLLS_TO_SPEED_UP = 6
_EMA_WEIGHT = 0.25
_FATAL_TRANSPORT_MARKERS = (
    "closed the rfcomm socket",
    "session is not connected",
    "bad file descriptor",
    "broken pipe",
    "connection reset",
    "host is down",
)


class ObdPidFailureKind(StrEnum):
    """Why a PID request gave no value."""

    TIMEOUT = "timeout"
    TRANSPORT = "transport"
    FATAL_TRANSPORT = "fatal_transport"
    NO_DATA = "no_data"
    PARSE_ERROR = "parse_error"


@dataclass(frozen=True, slots=True)
class ObdPidRead:
    """One PID request: its value, or why there is none."""

    value: float | None
    started_at_s: float
    duration_s: float
    raw_response: str | None = None
    error: str | None = None
    failure_kind: ObdPidFailureKind | None = None

    @property
    def completed_at_s(self) -> float:
        return self.started_at_s + self.duration_s


@dataclass(frozen=True, slots=True)
class ObdPollResult:
    """The PID reads of one poll; ``None`` for a PID that was not requested."""

    rpm: ObdPidRead | None = None
    speed: ObdPidRead | None = None

    @property
    def reads(self) -> tuple[ObdPidRead, ...]:
        return tuple(read for read in (self.rpm, self.speed) if read is not None)

    @property
    def raw_response(self) -> str | None:
        return " | ".join(read.raw_response for read in self.reads if read.raw_response) or None

    @property
    def error(self) -> str | None:
        return next((read.error for read in self.reads if read.error), None)

    @property
    def connection_lost(self) -> bool:
        return any(read.failure_kind is ObdPidFailureKind.FATAL_TRANSPORT for read in self.reads)


@dataclass(frozen=True, slots=True)
class ObdPollPlan:
    """The request timeout of each PID that is due; ``None`` when it is not."""

    rpm_timeout_s: float | None
    speed_timeout_s: float | None


def execute_poll_plan(
    session: Elm327Session, *, plan: ObdPollPlan, monotonic: Callable[[], float]
) -> ObdPollResult:
    """Request the due PIDs; a failed RPM request skips the speed request."""
    rpm: ObdPidRead | None = None
    speed: ObdPidRead | None = None
    if plan.rpm_timeout_s is not None:
        rpm = _request_pid(
            session, "010C", "RPM", parse_pid_010c_rpm, plan.rpm_timeout_s, monotonic
        )
    if plan.speed_timeout_s is not None and (rpm is None or rpm.error is None):
        speed = _request_pid(
            session, "010D", "speed", parse_pid_010d_speed_kmh, plan.speed_timeout_s, monotonic
        )
    return ObdPollResult(rpm=rpm, speed=speed)


def _request_pid(
    session: Elm327Session,
    command: str,
    label: str,
    parse: Callable[[str], float | None],
    timeout_s: float,
    monotonic: Callable[[], float],
) -> ObdPidRead:
    started_at_s = monotonic()
    raw_response: str | None = None
    value: float | None = None
    error: str | None = None
    failure_kind: ObdPidFailureKind | None = None
    try:
        raw_response = session.request(command, timeout_s=timeout_s)
    except ObdTransportError as exc:
        failure_kind = _transport_failure_kind(str(exc))
        error = (
            f"Timed out waiting for PID {command} response"
            if failure_kind is ObdPidFailureKind.TIMEOUT
            else f"PID {command} request failed: {exc}"
        )
    duration_s = max(0.0, monotonic() - started_at_s)
    if raw_response is not None:
        value = parse(raw_response)
        if value is None and elm_response_has_no_data(raw_response):
            failure_kind = ObdPidFailureKind.NO_DATA
            error = f"ECU returned no {label} data for PID {command}"
        elif value is None:
            failure_kind = ObdPidFailureKind.PARSE_ERROR
            error = f"Unexpected {label} response for PID {command}: {raw_response or '<empty>'}"
    return ObdPidRead(
        value=value,
        started_at_s=started_at_s,
        duration_s=duration_s,
        raw_response=raw_response,
        error=error,
        failure_kind=failure_kind,
    )


def _transport_failure_kind(error: str) -> ObdPidFailureKind:
    lowered = error.lower()
    if "timed out" in lowered:
        return ObdPidFailureKind.TIMEOUT
    if any(marker in lowered for marker in _FATAL_TRANSPORT_MARKERS):
        return ObdPidFailureKind.FATAL_TRANSPORT
    return ObdPidFailureKind.TRANSPORT


class ObdPollingCadence:
    """When to poll next in one adapter session, and that session's poll metrics."""

    def __init__(self) -> None:
        self.timeout_count = 0
        self.error_count = 0
        self.last_raw_response: str | None = None
        self._request_rtt_s: float | None = None
        self._effective_rpm_interval_s: float | None = None
        self._last_rpm_poll_at: float | None = None
        self._interval_index = 0
        self._stable_polls = 0
        self._speed_degraded = False
        self._next_rpm_at = 0.0
        self._next_speed_at = 0.0

    @property
    def rpm_interval_s(self) -> float:
        return _RPM_INTERVALS_S[self._interval_index]

    @property
    def rpm_effective_hz(self) -> float | None:
        interval_s = self._effective_rpm_interval_s
        return None if interval_s is None else round(1.0 / interval_s, 2)

    @property
    def request_rtt_ms(self) -> float | None:
        return None if self._request_rtt_s is None else round(self._request_rtt_s * 1000.0, 1)

    @property
    def backoff_active(self) -> bool:
        return self._interval_index > 0

    @property
    def poll_mode(self) -> str:
        mode = "rpm_only" if self._speed_degraded else "rpm_priority"
        return f"{mode}_backoff" if self.backoff_active else mode

    def next_wait_s(self, now_s: float) -> float:
        return max(0.0, min(self._next_rpm_at, self._next_speed_at) - now_s)

    def plan_poll(self, now_s: float) -> ObdPollPlan:
        interval_s = self.rpm_interval_s
        return ObdPollPlan(
            rpm_timeout_s=(
                _clamped(interval_s * 4.0, 0.2, 2.0) if now_s >= self._next_rpm_at else None
            ),
            speed_timeout_s=(
                _clamped(interval_s * 2.0, 0.2, 0.75) if now_s >= self._next_speed_at else None
            ),
        )

    def record(self, result: ObdPollResult) -> None:
        """Take one poll's timings and failures into account for the next."""
        self.last_raw_response = result.raw_response
        for read in result.reads:
            self._request_rtt_s = _moving_average(self._request_rtt_s, read.duration_s)
            if read.failure_kind is ObdPidFailureKind.TIMEOUT:
                self.timeout_count += 1
            elif read.failure_kind not in (None, ObdPidFailureKind.NO_DATA):
                self.error_count += 1
        if result.rpm is not None:
            if self._last_rpm_poll_at is not None:
                self._effective_rpm_interval_s = _moving_average(
                    self._effective_rpm_interval_s,
                    max(0.001, result.rpm.started_at_s - self._last_rpm_poll_at),
                )
            self._last_rpm_poll_at = result.rpm.started_at_s
            self._adapt_interval(result.rpm)
            self._next_rpm_at = result.rpm.started_at_s + self.rpm_interval_s
        if result.speed is not None:
            self._speed_degraded = result.speed.value is None
            self._next_speed_at = result.speed.started_at_s + _clamped(
                self.rpm_interval_s * 4.0, 0.5, 1.5
            )

    def _adapt_interval(self, rpm: ObdPidRead) -> None:
        """Slow down at once when the adapter falls behind; speed up after a stable while."""
        if rpm.error is not None or rpm.duration_s > self.rpm_interval_s:
            self._interval_index = min(self._interval_index + 1, len(_RPM_INTERVALS_S) - 1)
            self._stable_polls = 0
            return
        self._stable_polls += 1
        if self._interval_index == 0 or self._stable_polls < _STABLE_POLLS_TO_SPEED_UP:
            return
        rtt_s = rpm.duration_s if self._request_rtt_s is None else self._request_rtt_s
        if rtt_s <= _RPM_INTERVALS_S[self._interval_index - 1] * 0.9:
            self._interval_index -= 1
            self._stable_polls = 0


def _clamped(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def _moving_average(current: float | None, sample: float) -> float:
    return sample if current is None else (1.0 - _EMA_WEIGHT) * current + _EMA_WEIGHT * sample
