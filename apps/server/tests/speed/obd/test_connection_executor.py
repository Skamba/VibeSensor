from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock

import pytest
from test_support.obd_runtime import (
    FakeClock,
    ObdRuntimeParts,
    build_connected_obd_runtime_parts,
    build_obd_runtime_parts,
)

from vibesensor.speed.obd.connection_executor import ObdConnectionLoopState
from vibesensor.speed.obd.connection_plan import ObdConnectionStep, ObdConnectionStepKind
from vibesensor.speed.obd.elm327 import ObdTransportError


def _obd_selected_parts(**kwargs: Any) -> ObdRuntimeParts:
    """Runtime parts with OBD selected: the loop plans a connect only then."""
    parts = build_obd_runtime_parts(**kwargs)
    parts.obd.apply_speed_source_settings(
        effective_speed_kmh=None,
        manual_source_selected=False,
        selected_source="obd2",
        obd_device_mac="02000000004d",
        obd_device_name="OBDLink MX+",
    )
    return parts


@pytest.mark.asyncio
async def test_executor_closes_replaced_session_before_returning_to_planning() -> None:
    clock = FakeClock()
    parts = build_connected_obd_runtime_parts(clock=clock)

    state = ObdConnectionLoopState(
        session=parts.session,
        session_device_mac="02000000004d",
        reconnect_delay_s=4.0,
    )
    next_state = await parts.executor.execute(
        state=state,
        step=ObdConnectionStep(
            kind=ObdConnectionStepKind.REPLACE_SESSION,
            close_session=True,
        ),
    )

    parts.session.close.assert_called_once_with()
    assert next_state.session is None
    assert next_state.session_device_mac is None
    assert next_state.reconnect_delay_s == pytest.approx(4.0)


@pytest.mark.asyncio
async def test_executor_marks_disconnected_and_backs_off_after_connect_failure() -> None:
    clock = FakeClock()
    admin_client = MagicMock()
    admin_client.device_info.side_effect = OSError("rfcomm busy")
    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    parts = _obd_selected_parts(
        clock=clock,
        admin_client=admin_client,
        sleep=record_sleep,
    )
    next_state = await parts.executor.execute(
        state=ObdConnectionLoopState(reconnect_delay_s=2.0),
        step=ObdConnectionStep(
            kind=ObdConnectionStepKind.CONNECT,
            mac_address="02000000004d",
            configured_name="OBDLink MX+",
        ),
    )

    status = parts.obd.status_snapshot()
    assert sleeps == [2.0]
    assert status.connection_state == "disconnected"
    assert status.last_error == "rfcomm busy"
    assert next_state.session is None
    assert next_state.session_device_mac is None
    assert next_state.reconnect_delay_s == pytest.approx(4.0)


@pytest.mark.asyncio
async def test_executor_connect_step_marks_connected_without_closing_initialized_session() -> None:
    clock = FakeClock()
    parts = _obd_selected_parts(clock=clock)

    next_state = await parts.executor.execute(
        state=ObdConnectionLoopState(),
        step=ObdConnectionStep(
            kind=ObdConnectionStepKind.CONNECT,
            mac_address="02000000004d",
            configured_name="OBDLink MX+",
        ),
    )

    status = parts.obd.status_snapshot()
    assert next_state.session is parts.session
    assert next_state.session_device_mac == "02000000004d"
    assert next_state.reconnect_delay_s == pytest.approx(1.0)
    parts.session.initialize.assert_called_once_with()
    parts.session.close.assert_not_called()
    # Shown as stale until the first speed reading arrives.
    assert parts.obd._state.connection_state == "connected"
    assert status.device_mac == "02000000004d"
    assert status.connected is True


@pytest.mark.asyncio
async def test_executor_connect_step_backs_off_after_initialize_transport_error() -> None:
    clock = FakeClock()
    session = MagicMock()
    session.initialize.side_effect = ObdTransportError("no prompt from adapter")
    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    parts = _obd_selected_parts(clock=clock, session=session, sleep=record_sleep)

    next_state = await parts.executor.execute(
        state=ObdConnectionLoopState(reconnect_delay_s=2.0),
        step=ObdConnectionStep(
            kind=ObdConnectionStepKind.CONNECT,
            mac_address="02000000004d",
            configured_name="OBDLink MX+",
        ),
    )

    status = parts.obd.status_snapshot()
    session.close.assert_called_once_with()
    assert sleeps == [2.0]
    assert status.connection_state == "disconnected"
    assert status.last_error == "no prompt from adapter"
    assert next_state.session is None
    assert next_state.session_device_mac is None
    assert next_state.reconnect_delay_s == pytest.approx(4.0)


@pytest.mark.asyncio
async def test_executor_connect_step_closes_session_and_propagates_unexpected_runtime_error() -> (
    None
):
    clock = FakeClock()
    session = MagicMock()
    session.initialize.side_effect = RuntimeError("session bug")
    parts = _obd_selected_parts(clock=clock, session=session)

    with pytest.raises(RuntimeError, match="session bug"):
        await parts.executor.execute(
            state=ObdConnectionLoopState(),
            step=ObdConnectionStep(
                kind=ObdConnectionStepKind.CONNECT,
                mac_address="02000000004d",
                configured_name="OBDLink MX+",
            ),
        )

    session.close.assert_called_once_with()


@pytest.mark.asyncio
async def test_executor_closes_session_and_backs_off_after_poll_connection_loss() -> None:
    clock = FakeClock()
    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    parts = build_connected_obd_runtime_parts(clock=clock, sleep=record_sleep)

    def request(command: str, *, timeout_s: float | None = None) -> str:
        del command, timeout_s
        raise ObdTransportError("Session is not connected")

    parts.session.request.side_effect = request

    next_state = await parts.executor.execute(
        state=ObdConnectionLoopState(
            session=parts.session,
            session_device_mac="02000000004d",
            reconnect_delay_s=4.0,
        ),
        step=ObdConnectionStep(kind=ObdConnectionStepKind.POLL),
    )

    status = parts.obd.status_snapshot()
    parts.session.close.assert_called_once_with()
    assert sleeps == [4.0]
    assert status.connection_state == "disconnected"
    assert status.last_error == "PID 010C request failed: Session is not connected"
    assert next_state.session is None
    assert next_state.session_device_mac is None
    assert next_state.reconnect_delay_s == pytest.approx(8.0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("adapter", "error"),
    [
        ({"paired": False}, "Configured OBD adapter is not paired"),
        ({"trusted": False}, "Configured OBD adapter is not trusted"),
        ({"rfcomm_channel": None}, "Bluetooth OBD adapter exposes no RFCOMM serial channel"),
    ],
    ids=["unpaired", "untrusted", "no-serial-channel"],
)
async def test_an_adapter_that_cannot_be_dialled_is_reported_and_retried_with_capped_back_off(
    adapter: dict[str, object],
    error: str,
) -> None:
    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    parts = _obd_selected_parts(clock=FakeClock(), sleep=record_sleep)
    parts.admin_client.device_info.return_value = replace(
        parts.admin_client.device_info.return_value, **adapter
    )
    connect = ObdConnectionStep(
        kind=ObdConnectionStepKind.CONNECT,
        mac_address="02000000004d",
        configured_name="OBDLink MX+",
    )

    state = ObdConnectionLoopState(reconnect_delay_s=20.0)
    for _ in range(2):
        state = await parts.executor.execute(state=state, step=connect)

    status = parts.obd.status_snapshot()
    assert status.connection_state == "disconnected"
    assert status.last_error == error
    assert sleeps == [20.0, 30.0]
    assert state.reconnect_delay_s == 30.0
    assert state.session is None
    parts.session.connect.assert_not_called()


@pytest.mark.asyncio
async def test_a_missing_or_idle_adapter_waits_and_starts_the_next_connect_at_the_first_delay() -> (
    None
):
    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    parts = build_connected_obd_runtime_parts(clock=FakeClock(), sleep=record_sleep)

    state = await parts.executor.execute(
        state=ObdConnectionLoopState(
            session=parts.session, session_device_mac="02000000004d", reconnect_delay_s=16.0
        ),
        step=ObdConnectionStep(
            kind=ObdConnectionStepKind.MISSING_CONFIG,
            close_session=True,
            error="No configured Bluetooth OBD adapter",
            sleep_s=5.0,
        ),
    )

    status = parts.obd.status_snapshot()
    parts.session.close.assert_called_once_with()
    assert status.connection_state == "disconnected"
    assert status.last_error == "No configured Bluetooth OBD adapter"
    assert state == ObdConnectionLoopState()

    state = await parts.executor.execute(
        state=replace(state, reconnect_delay_s=8.0),
        step=ObdConnectionStep(kind=ObdConnectionStepKind.IDLE, sleep_s=2.0),
    )
    assert state.reconnect_delay_s == 1.0
    assert sleeps == [5.0, 2.0]
