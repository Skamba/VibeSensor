from __future__ import annotations

from unittest.mock import MagicMock

from test_support.obd_runtime import FakeClock, pid_read

from vibesensor.speed.obd.elm327 import ObdTransportError
from vibesensor.speed.obd.polling import (
    ObdPidFailureKind,
    ObdPollingCadence,
    ObdPollPlan,
    ObdPollResult,
    execute_poll_plan,
)


def test_a_lost_connection_skips_the_speed_request() -> None:
    clock = FakeClock()
    session = MagicMock()

    def request(command: str, *, timeout_s: float) -> str:
        assert (command, timeout_s) == ("010C", 0.2)
        clock.advance(0.05)
        raise ObdTransportError("Session is not connected")

    session.request.side_effect = request

    result = execute_poll_plan(
        session, plan=ObdPollPlan(rpm_timeout_s=0.2, speed_timeout_s=0.2), monotonic=clock
    )

    assert result.rpm is not None
    assert result.rpm.failure_kind is ObdPidFailureKind.FATAL_TRANSPORT
    assert result.rpm.duration_s == 0.05
    assert result.error == "PID 010C request failed: Session is not connected"
    assert result.connection_lost is True
    assert result.speed is None


def test_the_cadence_backs_off_for_a_slow_adapter() -> None:
    cadence = ObdPollingCadence()
    cadence.record(
        ObdPollResult(
            rpm=pid_read(1726.0, started_at_s=0.0, duration_s=0.12, raw_response="410C1AF8"),
            speed=pid_read(
                None, started_at_s=0.12, duration_s=0.2, failure_kind=ObdPidFailureKind.TIMEOUT
            ),
        )
    )

    assert cadence.poll_mode == "rpm_only_backoff"
    assert (cadence.timeout_count, cadence.error_count) == (1, 0)
    assert cadence.rpm_interval_s == 0.075
    assert cadence.request_rtt_ms == 140.0  # RTT average: 0.12 s, then 0.2 s at weight 0.25
    assert cadence.last_raw_response == "410C1AF8"
    # RPM is due again after 75 ms; speed, polled at a lower rate, is not.
    assert cadence.plan_poll(0.2) == ObdPollPlan(rpm_timeout_s=0.3, speed_timeout_s=None)


class _RpmPoller:
    """Feeds RPM polls to a cadence, each when it is due."""

    def __init__(self) -> None:
        self.cadence = ObdPollingCadence()
        self._now = 0.0

    def poll(self, duration_s: float) -> int:
        """Record one RPM poll that took *duration_s*; return the interval to the next in ms."""
        rpm = pid_read(800.0, started_at_s=self._now, duration_s=duration_s)
        self.cadence.record(ObdPollResult(rpm=rpm))
        self._now += max(duration_s, self.cadence.rpm_interval_s)
        return round(self.cadence.rpm_interval_s * 1000)


def test_rpm_polling_slows_for_a_slow_adapter_and_recovers_when_it_is_fast_again() -> None:
    """Backing off without recovering would leave RPM, which places engine orders, sparse."""
    poller = _RpmPoller()

    slowed = [poller.poll(0.4) for _ in range(10)]
    recovered = [poller.poll(0.02) for _ in range(200)]

    assert slowed[0] == 75
    assert slowed[-1] == 500  # the first step a 0.4 s response fits
    assert poller.cadence.backoff_active is False
    assert recovered[-1] == 50
    assert recovered.index(50) < 100


def test_rpm_polling_speeds_up_only_after_six_good_polls_in_a_row() -> None:
    poller = _RpmPoller()
    assert poller.poll(0.06) == 75  # slower than the 50 ms target: one step back

    # The response-time average drops below 90 % of 50 ms by the second fast poll,
    # but one step faster needs six good polls in a row.
    assert [poller.poll(0.01) for _ in range(6)] == [75, 75, 75, 75, 75, 50]


def test_rpm_polling_stays_slower_while_responses_would_not_fit_the_faster_step() -> None:
    poller = _RpmPoller()
    assert poller.poll(0.06) == 75

    # 46 ms fits the 75 ms target (no back-off) but not 90 % of the 50 ms step.
    assert {poller.poll(0.046) for _ in range(50)} == {75}
    # Once they do, it speeds up.
    assert 50 in [poller.poll(0.04) for _ in range(20)]
