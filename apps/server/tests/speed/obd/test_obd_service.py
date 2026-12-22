"""``ObdService``: its connection loop, readings, status and settings."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace

import pytest
from test_support.obd_runtime import (
    OBD_CONFIG,
    OBD_DEVICE,
    FakeClock,
    ObdRuntimeParts,
    build_obd_runtime_parts,
    pid_read,
)

from vibesensor.common.operational_errors import ExternalCommandError
from vibesensor.common.privileged_helper import PrivilegedHelperUnavailableError
from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.speed.obd.elm327 import ObdTransportError
from vibesensor.speed.obd.polling import ObdPidFailureKind, ObdPollResult
from vibesensor.speed.speed_source_config import SpeedSourceConfig
from vibesensor.web.obd_status_presentation import obd_debug_hint

_GPS_CONFIG = replace(OBD_CONFIG, speed_source=SpeedSourceKind.GPS)


class _LoopRun:
    """Runs the connection loop on a fake clock that advances with each sleep.

    The loop is cancelled in its sleep number *sleeps*; *on_sleep* sees each one first.
    """

    def __init__(
        self,
        *,
        sleeps: int,
        config: SpeedSourceConfig = OBD_CONFIG,
        on_sleep: Callable[[ObdRuntimeParts, int], None] | None = None,
    ) -> None:
        self.clock = FakeClock(now=100.0)
        self.delays: list[float] = []
        self.closed_before_stop = 0
        self._limit = sleeps
        self._on_sleep = on_sleep
        self.parts = build_obd_runtime_parts(clock=self.clock, config=config, sleep=self._sleep)

    async def _sleep(self, seconds: float) -> None:
        self.delays.append(seconds)
        if self._on_sleep is not None:
            self._on_sleep(self.parts, len(self.delays))
        if len(self.delays) == self._limit:
            self.closed_before_stop = self.parts.session.close.call_count
            raise asyncio.CancelledError
        self.clock.advance(seconds)

    async def run(self) -> None:
        with pytest.raises(asyncio.CancelledError):
            await self.parts.obd.run()


def _answers(run: _LoopRun, **durations: float) -> Callable[..., str]:
    """An adapter that answers 1726 rpm and 40 km/h; ``rpm_s``/``speed_s`` say how fast."""

    def answer(command: str, *, timeout_s: float) -> str:
        del timeout_s
        run.clock.advance(durations.get("rpm_s" if command == "010C" else "speed_s", 0.01))
        return "410C1AF8" if command == "010C" else "410D28"

    return answer


@pytest.mark.asyncio
async def test_the_loop_connects_and_polls_rpm_faster_than_speed() -> None:
    run = _LoopRun(sleeps=3)
    session, obd = run.parts.session, run.parts.obd
    session.request.side_effect = _answers(run)

    await run.run()

    session.connect.assert_called_once_with("02000000004d", 1)
    session.initialize.assert_called_once_with()
    assert [(c.args[0], c.kwargs["timeout_s"]) for c in session.request.call_args_list] == [
        ("010C", 0.2),
        ("010D", 0.2),
        ("010C", 0.2),
        ("010C", 0.2),
    ]
    assert obd.resolve_speed().source == "obd2"
    assert obd.resolve_speed().speed_mps == pytest.approx(40.0 / 3.6)
    status = obd.status_snapshot()
    assert status.connection_state == "connected"
    assert (status.paired, status.trusted, status.connected) == (True, True, True)
    assert status.last_speed_kmh == pytest.approx(40.0)
    assert status.last_rpm == pytest.approx(1726.0)
    assert status.rpm_target_interval_ms == 50
    assert status.rpm_effective_hz == pytest.approx(20.0)
    assert status.poll_mode == "rpm_priority"
    assert status.backoff_active is False
    assert status.reconnect_delay_s is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "reported"),
    [
        (OSError("rfcomm busy"), "rfcomm busy"),
        (ExternalCommandError("bluetoothctl exited 1"), "bluetoothctl exited 1"),
    ],
)
async def test_a_failed_connect_is_retried_with_capped_back_off(
    error: Exception, reported: str
) -> None:
    run = _LoopRun(sleeps=7)
    run.parts.admin_client.device_info.side_effect = error

    await run.run()

    assert run.delays == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    status = run.parts.obd.status_snapshot()
    assert (status.connection_state, status.last_error) == ("disconnected", reported)
    assert status.reconnect_delay_s == 30.0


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
async def test_an_adapter_that_cannot_be_dialled_is_reported(
    adapter: dict[str, object], error: str
) -> None:
    run = _LoopRun(sleeps=1)
    run.parts.admin_client.device_info.return_value = replace(OBD_DEVICE, **adapter)

    await run.run()

    status = run.parts.obd.status_snapshot()
    assert (status.connection_state, status.last_error) == ("disconnected", error)
    run.parts.session.connect.assert_not_called()


@pytest.mark.asyncio
async def test_an_adapter_that_does_not_initialize_is_hung_up_before_the_retry() -> None:
    run = _LoopRun(sleeps=1)
    run.parts.session.initialize.side_effect = ObdTransportError("no prompt from adapter")

    await run.run()

    assert run.closed_before_stop == 1
    assert run.parts.obd.status_snapshot().last_error == "no prompt from adapter"


@pytest.mark.asyncio
async def test_a_connection_lost_in_a_poll_is_hung_up_and_retried() -> None:
    run = _LoopRun(sleeps=2)
    run.parts.session.request.side_effect = ObdTransportError("Session is not connected")

    await run.run()

    assert run.delays == [1.0, 1.0]  # the reconnect worked, so the delay did not grow
    assert run.closed_before_stop == 2
    status = run.parts.obd.status_snapshot()
    assert (status.connection_state, status.connected) == ("disconnected", False)
    assert status.last_error == "PID 010C request failed: Session is not connected"


@pytest.mark.asyncio
async def test_without_a_configured_adapter_the_loop_waits() -> None:
    run = _LoopRun(sleeps=2, config=replace(OBD_CONFIG, obd_device_mac=None, obd_device_name=None))

    await run.run()

    status = run.parts.obd.status_snapshot()
    assert run.delays == [1.0, 1.0]
    assert status.connection_state == "disconnected"
    assert status.last_error == "No configured Bluetooth OBD adapter"
    run.parts.admin_client.device_info.assert_not_called()


@pytest.mark.asyncio
async def test_a_changed_adapter_replaces_the_session() -> None:
    other = replace(OBD_CONFIG, obd_device_mac="00043e5a4a4e")

    def change_adapter(parts: ObdRuntimeParts, sleep_number: int) -> None:
        if sleep_number == 1:
            parts.admin_client.device_info.return_value = replace(
                OBD_DEVICE, mac_address="00043e5a4a4e"
            )
            parts.obd.apply_settings(other)

    run = _LoopRun(sleeps=2, on_sleep=change_adapter)
    run.parts.session.request.side_effect = _answers(run)

    await run.run()

    assert [call.args[0] for call in run.parts.session.connect.call_args_list] == [
        "02000000004d",
        "00043e5a4a4e",
    ]
    assert run.closed_before_stop == 1


@pytest.mark.asyncio
async def test_deselecting_obd_hangs_up_and_idles() -> None:
    def select_gps(parts: ObdRuntimeParts, sleep_number: int) -> None:
        if sleep_number == 1:
            parts.obd.apply_settings(_GPS_CONFIG)

    run = _LoopRun(sleeps=2, on_sleep=select_gps)
    run.parts.session.request.side_effect = _answers(run)

    await run.run()

    assert run.closed_before_stop == 1
    assert run.delays[-1] == 1.0
    assert run.parts.obd.status_snapshot().connection_state == "idle"


@pytest.mark.parametrize("connect_fails", [False, True], ids=["connected", "failed"])
@pytest.mark.asyncio
async def test_a_connect_finishing_after_obd_is_deselected_leaves_it_idle(
    connect_fails: bool,
) -> None:
    """The connect runs in a worker thread for seconds; switching to GPS meanwhile
    must not leave the status reporting an adapter the loop no longer uses."""
    run = _LoopRun(sleeps=1)

    def initialize() -> None:
        run.parts.obd.apply_settings(_GPS_CONFIG)
        if connect_fails:
            raise ObdTransportError("Adapter did not answer ATZ")

    run.parts.session.initialize.side_effect = initialize

    await run.run()

    assert run.closed_before_stop == 1
    status = run.parts.obd.status_snapshot()
    assert (status.connection_state, status.connected, status.last_error) == ("idle", False, None)
    assert status.reconnect_delay_s is None


def test_a_poll_finishing_after_obd_is_deselected_leaves_it_idle() -> None:
    parts = _connected_parts(FakeClock())
    parts.obd.apply_settings(_GPS_CONFIG)

    assert parts.obd.apply_poll_result(ObdPollResult(speed=pid_read(50.0, started_at_s=0.0)))

    status = parts.obd.status_snapshot()
    assert (status.connection_state, status.connected) == ("idle", False)
    assert status.last_speed_kmh is None


@pytest.mark.asyncio
@pytest.mark.parametrize("crash_in", ["initialize", "request"])
async def test_a_crash_hangs_up_the_adapter(crash_in: str) -> None:
    """The supervisor restarts a crashed loop; the adapter takes one RFCOMM link at a time."""
    parts = build_obd_runtime_parts(clock=FakeClock())
    getattr(parts.session, crash_in).side_effect = RuntimeError("bug")

    with pytest.raises(RuntimeError, match="bug"):
        await parts.obd.run()

    parts.session.close.assert_called_once_with()


@pytest.mark.asyncio
async def test_stopping_the_server_hangs_up_the_adapter() -> None:
    run = _LoopRun(sleeps=1)
    run.parts.session.request.side_effect = _answers(run)

    await run.run()

    assert run.closed_before_stop == 0
    run.parts.session.close.assert_called_once_with()


def _connected_parts(
    clock: FakeClock, *, config: SpeedSourceConfig = OBD_CONFIG
) -> ObdRuntimeParts:
    parts = build_obd_runtime_parts(clock=clock, config=config)
    parts.obd.mark_connected(replace(OBD_DEVICE, connected=True))
    return parts


def test_the_last_rpm_stands_for_two_seconds() -> None:
    clock = FakeClock()
    parts = _connected_parts(clock)
    parts.obd.apply_poll_result(ObdPollResult(rpm=pid_read(1726.0, started_at_s=0.0)))
    timeout = pid_read(None, started_at_s=0.05, failure_kind=ObdPidFailureKind.TIMEOUT)
    assert parts.obd.apply_poll_result(ObdPollResult(rpm=timeout))

    clock.now = 2.0
    assert parts.obd.engine_rpm == 1726.0
    clock.now = 2.1
    assert parts.obd.engine_rpm is None
    status = parts.obd.status_snapshot()
    assert (status.timeout_count, status.backoff_active) == (1, True)


def test_a_stale_speed_falls_back_to_the_manual_speed() -> None:
    clock = FakeClock(now=90.0)
    parts = _connected_parts(clock, config=replace(OBD_CONFIG, manual_speed_kph=54.0))
    parts.obd.apply_poll_result(ObdPollResult(speed=pid_read(36.0, started_at_s=90.0)))
    clock.now = 100.0

    resolution = parts.obd.resolve_speed()

    assert resolution.source == "fallback_manual"
    assert resolution.speed_mps == pytest.approx(54.0 / 3.6)
    assert resolution.fallback_active is True
    status = parts.obd.status_snapshot()
    assert (status.connection_state, status.last_sample_age_s) == ("stale", 10.0)


@pytest.mark.parametrize(
    ("target_s", "speed_kmh"),
    [
        pytest.param(100.0, 36.0, id="at-a-reading"),
        pytest.param(100.25, 40.5, id="between-readings-interpolated"),
        pytest.param(101.5, 54.0, id="past-the-last-within-tolerance"),
        pytest.param(103.0, None, id="beyond-tolerance"),
    ],
)
def test_a_sample_window_gets_the_readings_of_its_own_time(
    target_s: float, speed_kmh: float | None
) -> None:
    """Each window is labelled with the speed when it was measured, not the latest one."""
    parts = _connected_parts(FakeClock(now=100.0))
    for at_s, kmh in ((100.0, 36.0), (101.0, 54.0)):
        parts.obd.apply_poll_result(
            ObdPollResult(
                rpm=pid_read(kmh * 50, started_at_s=at_s), speed=pid_read(kmh, started_at_s=at_s)
            )
        )

    speed_mps, rpm = parts.obd.speed_at(target_s), parts.obd.engine_rpm_at(target_s)

    if speed_kmh is None:
        assert (speed_mps, rpm) == (None, None)
    else:
        assert speed_mps == pytest.approx(speed_kmh / 3.6)
        assert rpm == pytest.approx(speed_kmh * 50)


def test_polling_figures_are_shown_only_while_obd_is_in_use() -> None:
    parts = _connected_parts(FakeClock(now=100.0))
    parts.obd.apply_poll_result(ObdPollResult(rpm=pid_read(1726.0, started_at_s=99.0)))
    connected = parts.obd.status_snapshot()
    lost = pid_read(None, started_at_s=99.5, failure_kind=ObdPidFailureKind.FATAL_TRANSPORT)
    assert not parts.obd.apply_poll_result(ObdPollResult(rpm=lost), reconnect_delay_s=4.0)
    disconnected = parts.obd.status_snapshot()
    parts.obd.apply_settings(_GPS_CONFIG)
    deselected = parts.obd.status_snapshot()

    assert (connected.poll_mode, connected.rpm_sample_age_s) == ("rpm_priority", 1.0)
    assert (disconnected.poll_mode, disconnected.reconnect_delay_s) == (None, 4.0)
    assert disconnected.rpm_target_interval_ms == 75
    assert (deselected.last_rpm, deselected.rpm_sample_age_s) == (1726.0, None)
    assert (deselected.rpm_target_interval_ms, deselected.request_rtt_ms) == (None, None)
    assert (deselected.poll_mode, deselected.backoff_active) == (None, False)


@pytest.mark.parametrize(
    ("config", "state"),
    [
        pytest.param(replace(OBD_CONFIG, obd_device_mac="00043e5a4a4e"), "disconnected", id="new"),
        pytest.param(replace(OBD_CONFIG, obd_device_mac=None), "disconnected", id="none"),
        pytest.param(_GPS_CONFIG, "idle", id="deselected"),
    ],
)
def test_settings_that_drop_the_adapter_forget_what_was_observed(
    config: SpeedSourceConfig, state: str
) -> None:
    parts = _connected_parts(FakeClock())

    parts.obd.apply_settings(config)

    status = parts.obd.status_snapshot()
    assert status.connection_state == state
    assert status.device_mac == config.obd_device_mac
    assert (status.paired, status.connected, status.rfcomm_channel) == (False, False, None)
    assert status.last_error is None


def test_other_settings_keep_the_connection() -> None:
    parts = _connected_parts(FakeClock())

    parts.obd.apply_settings(replace(OBD_CONFIG, stale_timeout_s=20.0))

    status = parts.obd.status_snapshot()
    # Stale: connected, but without a speed so far.
    assert (status.connection_state, status.paired) == ("stale", True)


def test_the_adapter_is_looked_up_only_when_asked() -> None:
    parts = build_obd_runtime_parts(clock=FakeClock())
    before = parts.obd.status_snapshot()

    parts.obd.refresh_obd_status()
    after = parts.obd.status_snapshot()

    assert (before.device_mac, before.paired, before.trusted) == ("02000000004d", False, False)
    assert (after.device_mac, after.paired, after.trusted) == ("02000000004d", True, True)
    parts.admin_client.device_info.assert_called_once_with("02000000004d")


@pytest.mark.parametrize(
    ("error", "reported", "hint"),
    [
        (OSError("bluetoothctl missing"), "bluetoothctl missing", "power-cycling the adapter"),
        (
            PrivilegedHelperUnavailableError("Privileged helper socket is unavailable"),
            "Privileged helper socket is unavailable",
            "install_pi.sh",
        ),
    ],
)
def test_a_failed_lookup_is_reported_until_one_works(
    error: Exception, reported: str, hint: str
) -> None:
    parts = build_obd_runtime_parts(clock=FakeClock())
    parts.admin_client.device_info.side_effect = error
    parts.obd.refresh_obd_status()

    status = parts.obd.status_snapshot()
    assert status.last_error == status.helper_error == reported
    assert hint in str(obd_debug_hint(status))

    parts.admin_client.device_info.side_effect = None
    parts.obd.refresh_obd_status()
    assert parts.obd.status_snapshot().last_error is None


def test_a_lookup_that_outlived_its_adapter_is_ignored() -> None:
    parts = build_obd_runtime_parts(clock=FakeClock())

    def change_adapter(_mac_address: str) -> object:
        parts.obd.apply_settings(replace(OBD_CONFIG, obd_device_mac="00043e5a4a4e"))
        return OBD_DEVICE

    parts.admin_client.device_info.side_effect = change_adapter
    parts.obd.refresh_obd_status()

    status = parts.obd.status_snapshot()
    assert (status.device_mac, status.paired) == ("00043e5a4a4e", False)


def test_scan_and_pair_go_to_the_adapter_admin() -> None:
    parts = build_obd_runtime_parts(clock=FakeClock())
    parts.admin_client.scan_devices.return_value = [OBD_DEVICE]
    parts.admin_client.pair_device.return_value = OBD_DEVICE

    assert parts.obd.scan_obd_devices() == [OBD_DEVICE]
    assert parts.obd.pair_obd_device("02000000004d") == OBD_DEVICE
    parts.admin_client.pair_device.assert_called_once_with("02000000004d")
