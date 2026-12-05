from __future__ import annotations

from unittest.mock import MagicMock

from test_support.obd_runtime import FakeClock

from vibesensor.speed.obd.elm327 import ObdTransportError
from vibesensor.speed.obd.polling import (
    ObdPidFailureKind,
    ObdPidPollResult,
    ObdPollingCadence,
    ObdPollPlan,
    ObdPollResult,
    execute_poll_plan,
)


def test_execute_poll_plan_classifies_fatal_transport_and_skips_speed() -> None:
    clock = FakeClock()
    session = MagicMock()

    def request(command: str, *, timeout_s: float | None = None) -> str:
        assert command == "010C"
        assert timeout_s == 0.2
        clock.advance(0.05)
        raise ObdTransportError("Session is not connected")

    session.request.side_effect = request

    result = execute_poll_plan(
        session,
        plan=ObdPollPlan(
            rpm_due=True,
            speed_due=True,
            rpm_timeout_s=0.2,
            speed_timeout_s=0.2,
        ),
        monotonic=clock,
    )

    assert result.rpm.failure_kind is ObdPidFailureKind.FATAL_TRANSPORT
    assert result.rpm.error == "PID 010C request failed: Session is not connected"
    assert result.connection_lost is True
    assert result.speed.executed is False
    assert session.request.call_count == 1


def test_polling_cadence_backs_off_and_reports_snapshot() -> None:
    cadence = ObdPollingCadence(max_interval_s=0.75)
    cadence.reset(now=0.0)

    cadence.apply_result(
        ObdPollResult(
            rpm=ObdPidPollResult(
                value=0x1AF8 / 4.0,
                raw_response="410C1AF8",
                error=None,
                duration_s=0.12,
                executed=True,
                started_at_s=0.0,
            ),
            speed=ObdPidPollResult(
                value=None,
                raw_response=None,
                error="Timed out waiting for PID 010D response",
                duration_s=0.2,
                executed=True,
                started_at_s=0.12,
                failure_kind=ObdPidFailureKind.TIMEOUT,
            ),
        ),
        now=0.32,
    )

    snapshot = cadence.snapshot()
    plan = cadence.prepare_poll(now=0.2)

    assert snapshot.poll_mode == "rpm_only_backoff"
    assert snapshot.backoff_active is True
    assert snapshot.timeout_count == 1
    assert snapshot.error_count == 0
    assert snapshot.rpm_target_interval_ms == 75
    assert snapshot.request_rtt_ms == 140.0  # RTT average: 0.12 s, then 0.2 s at weight 0.25
    assert snapshot.last_raw_response == "410C1AF8"
    assert plan.rpm_due is True
    assert plan.speed_due is False
    assert plan.rpm_timeout_s == 0.3


def _rpm_poll(*, started_at_s: float, duration_s: float) -> ObdPollResult:
    return ObdPollResult(
        rpm=ObdPidPollResult(
            value=800.0,
            raw_response="410C0C80",
            error=None,
            duration_s=duration_s,
            executed=True,
            started_at_s=started_at_s,
        ),
        speed=ObdPidPollResult.skipped(),
    )


def test_rpm_polling_slows_for_a_slow_adapter_and_recovers_when_it_is_fast_again() -> None:
    """Backing off without recovering would leave RPM, which places engine orders, sparse."""
    cadence = ObdPollingCadence(max_interval_s=0.75)
    cadence.reset(now=0.0)
    now = 0.0

    def poll(duration_s: float) -> int:
        nonlocal now
        cadence.apply_result(_rpm_poll(started_at_s=now, duration_s=duration_s), now=now)
        now += max(duration_s, cadence.snapshot().rpm_target_interval_ms / 1000.0)
        return cadence.snapshot().rpm_target_interval_ms

    slowed = [poll(0.4) for _ in range(10)]
    recovered = [poll(0.02) for _ in range(200)]

    assert slowed[0] == 75
    assert slowed[-1] == 500  # the first step a 0.4 s response fits
    assert cadence.snapshot().backoff_active is False
    assert recovered[-1] == 50
    assert recovered.index(50) < 100


class _RpmPoller:
    """Feeds RPM poll results to a cadence and reports its target interval."""

    def __init__(self) -> None:
        self.cadence = ObdPollingCadence(max_interval_s=0.75)
        self.cadence.reset(now=0.0)
        self.now = 0.0

    def poll(self, duration_s: float) -> int:
        self.cadence.apply_result(
            _rpm_poll(started_at_s=self.now, duration_s=duration_s), now=self.now
        )
        self.now += max(duration_s, self.cadence.snapshot().rpm_target_interval_ms / 1000.0)
        return self.cadence.snapshot().rpm_target_interval_ms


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
