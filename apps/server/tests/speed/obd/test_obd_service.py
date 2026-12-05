from __future__ import annotations

import asyncio
import time
from unittest.mock import MagicMock

import pytest
from test_support.obd_runtime import (
    FakeClock as _FakeClock,
)
from test_support.obd_runtime import (
    build_connected_obd_runtime_parts as _connected_runtime_parts,
)
from test_support.obd_runtime import (
    build_obd_runtime_parts as _build_runtime_parts,
)

from vibesensor.common.privileged_helper import PrivilegedHelperUnavailableError
from vibesensor.speed.obd.connection_executor import ObdConnectionLoopState
from vibesensor.speed.obd.connection_plan import ObdConnectionStep, ObdConnectionStepKind
from vibesensor.speed.obd.elm327 import ObdTransportError
from vibesensor.speed.obd.models import ObdDeviceSnapshot
from vibesensor.speed.obd.polling import ObdPidFailureKind, ObdPidPollResult, ObdPollResult
from vibesensor.speed.obd.service import ObdService
from vibesensor.web.obd_status_presentation import obd_debug_hint


@pytest.mark.asyncio
async def test_obd_observation_prioritizes_rpm_and_keeps_speed_as_a_companion_poll() -> None:
    clock = _FakeClock(now=time.monotonic())
    started_at = clock.now
    calls: list[tuple[str, float | None]] = []
    rpm_responses = [("410C1AF8", 0.01), ("410C1AF8", 0.01)]
    speed_responses = [("410D28", 0.02)]
    parts = _connected_runtime_parts(clock=clock)

    def request(command: str, *, timeout_s: float | None = None) -> str:
        calls.append((command, timeout_s))
        if command == "010C":
            raw_response, duration_s = rpm_responses.pop(0)
            clock.advance(duration_s)
            return raw_response
        if command == "010D":
            raw_response, duration_s = speed_responses.pop(0)
            clock.advance(duration_s)
            return raw_response
        raise AssertionError(f"Unexpected PID request {command}")

    parts.session.request.side_effect = request

    state = ObdConnectionLoopState(session=parts.session, session_device_mac="02000000004d")
    state = await parts.executor.execute(
        state=state,
        step=ObdConnectionStep(kind=ObdConnectionStepKind.POLL),
    )
    clock.now = started_at + 0.05
    await parts.executor.execute(
        state=state,
        step=ObdConnectionStep(kind=ObdConnectionStepKind.POLL),
    )

    assert calls == [("010C", 0.2), ("010D", 0.2), ("010C", 0.2)]
    assert parts.obd.resolve_speed().source == "obd2"
    assert parts.obd.resolve_speed().speed_mps == pytest.approx(40.0 / 3.6)
    status = parts.obd.status_snapshot()
    assert status.last_speed_kmh == pytest.approx(40.0)
    assert status.last_rpm == pytest.approx(0x1AF8 / 4.0)
    assert status.rpm_target_interval_ms == 50
    assert status.rpm_effective_hz == pytest.approx(20.0)
    assert status.poll_mode == "rpm_priority"
    assert status.backoff_active is False
    assert status.connection_state == "connected"


@pytest.mark.asyncio
async def test_obd_observation_keeps_last_good_rpm_until_the_reference_goes_stale() -> None:
    clock = _FakeClock()
    rpm_responses = [("410C1AF8", 0.01)]
    speed_responses = [("410D28", 0.01)]
    parts = _connected_runtime_parts(clock=clock)

    def request(command: str, *, timeout_s: float | None = None) -> str:
        if command == "010C":
            if rpm_responses:
                raw_response, duration_s = rpm_responses.pop(0)
                clock.advance(duration_s)
                return raw_response
            clock.advance(timeout_s or 0.2)
            raise ObdTransportError("Timed out waiting for OBD response prompt")
        if command == "010D":
            raw_response, duration_s = speed_responses.pop(0)
            clock.advance(duration_s)
            return raw_response
        raise AssertionError(f"Unexpected PID request {command}")

    parts.session.request.side_effect = request

    state = ObdConnectionLoopState(session=parts.session, session_device_mac="02000000004d")
    state = await parts.executor.execute(
        state=state,
        step=ObdConnectionStep(kind=ObdConnectionStepKind.POLL),
    )
    clock.now = 0.05
    await parts.executor.execute(
        state=state,
        step=ObdConnectionStep(kind=ObdConnectionStepKind.POLL),
    )

    assert parts.obd.engine_rpm == pytest.approx(0x1AF8 / 4.0)
    clock.now = 1.99
    assert parts.obd.engine_rpm == pytest.approx(0x1AF8 / 4.0)
    clock.now = 2.11
    assert parts.obd.engine_rpm is None

    status = parts.obd.status_snapshot()
    assert status.timeout_count == 1
    assert status.backoff_active is True


@pytest.mark.asyncio
async def test_obd_connection_state_backs_off_and_stays_in_rpm_only_mode_when_speed_times_out() -> (
    None
):
    clock = _FakeClock()
    calls: list[tuple[str, float | None]] = []
    rpm_responses = [("410C1AF8", 0.12), ("410C1AF8", 0.06)]
    parts = _connected_runtime_parts(clock=clock)

    def request(command: str, *, timeout_s: float | None = None) -> str:
        calls.append((command, timeout_s))
        if command == "010C":
            raw_response, duration_s = rpm_responses.pop(0)
            clock.advance(duration_s)
            return raw_response
        if command == "010D":
            clock.advance(timeout_s or 0.2)
            raise ObdTransportError("Timed out waiting for OBD response prompt")
        raise AssertionError(f"Unexpected PID request {command}")

    parts.session.request.side_effect = request

    state = ObdConnectionLoopState(session=parts.session, session_device_mac="02000000004d")
    state = await parts.executor.execute(
        state=state,
        step=ObdConnectionStep(kind=ObdConnectionStepKind.POLL),
    )
    await parts.executor.execute(
        state=state,
        step=ObdConnectionStep(kind=ObdConnectionStepKind.POLL),
    )

    assert calls == [("010C", 0.2), ("010D", 0.2), ("010C", 0.3)]
    status = parts.obd.status_snapshot()
    assert status.poll_mode == "rpm_only_backoff"
    assert status.backoff_active is True
    assert status.timeout_count == 1
    assert status.error_count == 0
    assert status.rpm_target_interval_ms == 75
    assert status.request_rtt_ms == 120.0  # RTT average over 0.12, 0.2 and 0.06 s


def test_obd_runtime_projection_resolves_stale_speed_to_manual_fallback() -> None:
    parts = _build_runtime_parts(clock=lambda: 100.0)
    parts.obd.apply_speed_source_settings(
        effective_speed_kmh=54.0,
        manual_source_selected=False,
        stale_timeout_s=5.0,
        selected_source="obd2",
        obd_device_mac="02000000004d",
        obd_device_name="OBDLink MX+",
    )
    parts.obd._state.speed_snapshot = (10.0, 90.0)
    parts.obd.mark_connected()

    resolution = parts.obd.resolve_speed()

    assert resolution.source == "fallback_manual"
    assert resolution.speed_mps == pytest.approx(54.0 / 3.6)
    assert resolution.fallback_active is True


def test_obd_status_snapshot_does_not_refresh_admin_state_implicitly() -> None:
    admin_client = MagicMock()
    admin_client.device_info.return_value = ObdDeviceSnapshot(
        mac_address="02000000004d",
        name="OBDLink MX+",
        paired=True,
        trusted=True,
        connected=True,
        rfcomm_channel=1,
    )
    parts = _build_runtime_parts(clock=lambda: 100.0, admin_client=admin_client)
    parts.obd.apply_speed_source_settings(
        effective_speed_kmh=None,
        manual_source_selected=False,
        selected_source="obd2",
        obd_device_mac="02000000004d",
        obd_device_name="OBDLink MX+",
    )

    status = parts.obd.status_snapshot()

    assert status.device_mac == "02000000004d"
    assert status.paired is False
    assert status.trusted is False


def test_obd_status_reports_install_hint_when_privileged_helper_is_missing() -> None:
    admin_client = MagicMock()
    admin_client.device_info.side_effect = PrivilegedHelperUnavailableError(
        "Privileged helper socket /run/vibesensor-privileged.sock is unavailable"
    )
    parts = _build_runtime_parts(clock=lambda: 100.0, admin_client=admin_client)
    parts.obd.apply_speed_source_settings(
        effective_speed_kmh=None,
        manual_source_selected=False,
        selected_source="obd2",
        obd_device_mac="02000000004d",
        obd_device_name="OBDLink MX+",
    )

    parts.obd.refresh_obd_status()
    status = parts.obd.status_snapshot()

    assert "privileged helper" in str(status.last_error).lower()
    assert "install_pi.sh" in str(obd_debug_hint(status))


def test_obd_connection_state_marks_disconnected_after_fatal_poll_cycle() -> None:
    clock = _FakeClock()
    parts = _connected_runtime_parts(clock=clock)

    connection_lost = parts.obd.apply_poll_cycle(
        ObdPollResult(
            rpm=ObdPidPollResult(
                value=None,
                raw_response=None,
                error="PID 010C request failed: Session is not connected",
                duration_s=0.05,
                executed=True,
                failure_kind=ObdPidFailureKind.FATAL_TRANSPORT,
            ),
            speed=ObdPidPollResult.skipped(),
        ),
        reconnect_delay_s=4.0,
    )

    assert connection_lost is True
    status = parts.obd.status_snapshot()
    assert status.connection_state == "disconnected"
    assert status.last_error == "PID 010C request failed: Session is not connected"
    assert status.reconnect_delay_s == 4.0


def _apply_obd_settings(parts, *, selected_source: str, obd_device_mac: str | None) -> None:
    parts.obd.apply_speed_source_settings(
        effective_speed_kmh=None,
        manual_source_selected=False,
        stale_timeout_s=5.0,
        selected_source=selected_source,
        obd_device_mac=obd_device_mac,
        obd_device_name="OBDLink MX+",
    )


def test_obd_settings_change_to_new_device_disconnects_and_forgets_observed_device() -> None:
    parts = _connected_runtime_parts(clock=_FakeClock(now=100.0))
    parts.obd.mark_disconnected(error="link down")
    assert parts.obd.status_snapshot().paired is True

    _apply_obd_settings(parts, selected_source="obd2", obd_device_mac="00043e5a4a4e")

    assert parts.obd._state.connection_state == "disconnected"
    status = parts.obd.status_snapshot()
    assert status.device_mac == "00043e5a4a4e"
    assert status.paired is False
    assert status.rfcomm_channel is None
    assert status.last_error is None


def test_obd_settings_keep_connection_when_device_is_unchanged() -> None:
    parts = _connected_runtime_parts(clock=_FakeClock(now=100.0))

    _apply_obd_settings(parts, selected_source="obd2", obd_device_mac="02000000004d")

    assert parts.obd._state.connection_state == "connected"
    assert parts.obd.status_snapshot().paired is True


def test_obd_settings_missing_device_disconnects() -> None:
    parts = _connected_runtime_parts(clock=_FakeClock(now=100.0))

    _apply_obd_settings(parts, selected_source="obd2", obd_device_mac=None)

    assert parts.obd._state.connection_state == "disconnected"
    assert parts.obd.status_snapshot().paired is False


def test_obd_settings_idle_runtime_when_source_is_not_obd() -> None:
    parts = _connected_runtime_parts(clock=_FakeClock(now=100.0))

    _apply_obd_settings(parts, selected_source="gps", obd_device_mac="02000000004d")

    assert parts.obd._state.connection_state == "idle"
    assert parts.obd.status_snapshot().paired is False


def test_a_poll_finishing_after_obd_is_deselected_leaves_it_idle() -> None:
    """The poll runs in a worker thread; switching to GPS meanwhile must not
    leave the status reporting a connected adapter the loop no longer uses."""
    clock = _FakeClock()
    parts = _connected_runtime_parts(clock=clock)
    _apply_obd_settings(parts, selected_source="gps", obd_device_mac="02000000004d")

    connection_lost = parts.obd.apply_poll_cycle(
        ObdPollResult(
            rpm=ObdPidPollResult.skipped(),
            speed=ObdPidPollResult(
                value=50.0,
                raw_response="410D32",
                error=None,
                duration_s=0.05,
                executed=True,
                started_at_s=clock(),
            ),
        ),
    )

    assert connection_lost is False
    status = parts.obd.status_snapshot()
    assert status.connection_state == "idle"
    assert status.connected is False


async def _no_sleep(_seconds: float) -> None:
    return None


@pytest.mark.parametrize("connect_fails", [False, True], ids=["connected", "failed"])
@pytest.mark.asyncio
async def test_a_connect_finishing_after_obd_is_deselected_leaves_it_idle(
    connect_fails: bool,
) -> None:
    """The connect runs in a worker thread for seconds; switching to GPS meanwhile
    must not leave the status reporting an adapter the loop no longer uses."""
    parts = _build_runtime_parts(clock=_FakeClock(now=100.0), sleep=_no_sleep)
    _apply_obd_settings(parts, selected_source="obd2", obd_device_mac="02000000004d")

    def initialize() -> None:
        _apply_obd_settings(parts, selected_source="gps", obd_device_mac="02000000004d")
        if connect_fails:
            raise ObdTransportError("Adapter did not answer ATZ")

    parts.session.initialize.side_effect = initialize
    state = await parts.executor.execute(
        state=ObdConnectionLoopState(),
        step=ObdConnectionStep(kind=ObdConnectionStepKind.CONNECT, mac_address="02000000004d"),
    )
    step = parts.obd._plan_loop_step(
        session=state.session, session_device_mac=state.session_device_mac
    )
    state = await parts.executor.execute(state=state, step=step)

    assert step.kind is ObdConnectionStepKind.IDLE
    assert state.session is None
    assert parts.session.close.call_count == 1
    status = parts.obd.status_snapshot()
    assert (status.connection_state, status.connected, status.last_error) == ("idle", False, None)
    assert status.reconnect_delay_s is None


def _speed_reading(kmh: float, *, at_s: float) -> ObdPollResult:
    return ObdPollResult(
        rpm=ObdPidPollResult.skipped(),
        speed=ObdPidPollResult(
            value=kmh,
            raw_response="410D",
            error=None,
            duration_s=0.0,
            executed=True,
            started_at_s=at_s,
        ),
    )


@pytest.mark.parametrize(
    ("target_s", "speed_kmh", "aligned"),
    [
        pytest.param(100.0, 36.0, True, id="at-a-reading"),
        pytest.param(100.25, 40.5, True, id="between-readings-interpolated"),
        pytest.param(101.5, 54.0, True, id="past-the-last-within-tolerance"),
        pytest.param(103.0, None, False, id="beyond-tolerance"),
    ],
)
def test_a_sample_window_gets_the_obd_speed_of_its_own_time(
    target_s: float, speed_kmh: float | None, aligned: bool
) -> None:
    """Each window is labelled with the speed when it was measured, not the latest one."""
    clock = _FakeClock(now=100.0)
    parts = _connected_runtime_parts(clock=clock)
    _apply_obd_settings(parts, selected_source="obd2", obd_device_mac="02000000004d")
    for at_s, kmh in ((100.0, 36.0), (101.0, 54.0)):
        clock.now = at_s
        parts.obd.apply_poll_cycle(_speed_reading(kmh, at_s=at_s))
    clock.now = 103.0

    context = parts.obd.resolve_speed_context_at(target_s)

    assert context.resolved_speed_aligned is aligned
    if speed_kmh is None:
        assert context.resolved_speed_source != "obd2"
    else:
        assert context.resolved_speed_source == "obd2"
        assert context.resolved_speed_mps == pytest.approx(speed_kmh / 3.6)


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["server-stop", "crash-in-a-poll"])
async def test_the_connection_loop_hangs_up_the_adapter_however_it_ends(ending: str) -> None:
    """The supervisor restarts a crashed loop; the adapter takes one RFCOMM link at a time."""
    admin = MagicMock()
    admin.device_info.return_value = ObdDeviceSnapshot(
        mac_address="02000000004d",
        name="OBDLink MX+",
        paired=True,
        trusted=True,
        connected=False,
        rfcomm_channel=1,
    )
    session = MagicMock()
    polled = asyncio.Event()
    loop = asyncio.get_running_loop()

    def answer(command: str, *, timeout_s: float | None = None) -> str:
        del timeout_s
        loop.call_soon_threadsafe(polled.set)
        if ending == "crash-in-a-poll":
            raise RuntimeError("parser bug")
        return "410D28" if command == "010D" else "410C1AF8"

    session.request.side_effect = answer
    obd = ObdService(admin_client=admin, session_factory=lambda: session, poll_interval_s=0.01)
    obd.apply_speed_source_settings(
        effective_speed_kmh=None,
        manual_source_selected=False,
        stale_timeout_s=5.0,
        selected_source="obd2",
        obd_device_mac="02000000004d",
        obd_device_name="OBDLink MX+",
    )

    task = asyncio.create_task(obd.run())
    await asyncio.wait_for(polled.wait(), timeout=5)
    if ending == "server-stop":
        task.cancel()
    with pytest.raises(asyncio.CancelledError if ending == "server-stop" else RuntimeError):
        await task

    session.connect.assert_called_once_with("02000000004d", 1)
    session.close.assert_called_once_with()
