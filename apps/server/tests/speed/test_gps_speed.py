"""What ``GPSSpeedMonitor`` keeps of gpsd's messages."""

from __future__ import annotations

import time

import pytest

from vibesensor.speed.gps_speed import GPSSpeedMonitor


def _monitor_with(*messages: dict[str, object]) -> GPSSpeedMonitor:
    monitor = GPSSpeedMonitor(gps_enabled=True)
    monitor.mark_connected()
    for message in messages:
        monitor.handle_message(message)
    return monitor


def _tpv(speed: object, *, mode: int = 3, **fields: object) -> dict[str, object]:
    return {"class": "TPV", "mode": mode, "speed": speed, **fields}


@pytest.mark.parametrize(
    ("message", "speed_mps"),
    [
        pytest.param(_tpv(25.5), 25.5, id="3d-fix"),
        pytest.param(_tpv(11.1, mode=2), 11.1, id="2d-fix"),
        pytest.param(_tpv(6.2, eph=90.0, eps=-3.2, lat=0.0, lon=0.0), 6.2, id="poor-position"),
        pytest.param(_tpv(150.0), 150.0, id="fastest-plausible"),
        pytest.param(_tpv(150.1), None, id="receiver-glitch"),
        pytest.param(_tpv(8.8, mode=1), None, id="no-fix"),
        pytest.param(_tpv(None), None, id="no-speed"),
        pytest.param(_tpv(float("nan")), None, id="nan"),
        pytest.param(_tpv(-5.0), None, id="negative"),
    ],
)
def test_only_a_plausible_speed_with_a_fix_counts(
    message: dict[str, object], speed_mps: float | None
) -> None:
    monitor = _monitor_with(message)

    assert monitor.speed_mps == speed_mps
    assert monitor.speed_at(time.monotonic()) == speed_mps
    assert monitor.state.fix.mode == message["mode"]


def test_an_implausible_speed_keeps_the_last_good_one() -> None:
    assert _monitor_with(_tpv(10.0), _tpv(500.0)).speed_mps == 10.0


@pytest.mark.parametrize(
    ("speeds", "expected"),
    [
        pytest.param([12.0, 0.0], 12.0, id="first-zero-waits"),
        pytest.param([12.0, 0.0, 0.0], 12.0, id="second-zero-waits"),
        pytest.param([12.0, 0.0, 0.0, 0.0], 0.0, id="third-zero-counts"),
        pytest.param([12.0, 0.0, 0.0, 12.0, 0.0], 12.0, id="a-speed-restarts-the-count"),
        pytest.param([0.3, 0.0], 0.0, id="zero-from-walking-pace"),
        pytest.param([0.0], 0.0, id="first-reading"),
    ],
)
def test_a_sudden_zero_counts_once_repeated(speeds: list[float], expected: float) -> None:
    assert _monitor_with(*(_tpv(speed) for speed in speeds)).speed_mps == expected


def test_the_recorded_history_keeps_an_unconfirmed_zero() -> None:
    monitor = _monitor_with(_tpv(12.0), _tpv(0.0))

    assert [reading.value for reading in monitor.state.speed_history] == [12.0, 0.0]


def test_only_a_position_report_is_reported_as_data() -> None:
    monitor = GPSSpeedMonitor(gps_enabled=True)

    assert monitor.handle_message(_tpv(5.0)) is True
    assert monitor.handle_message({"class": "SKY", "satellites": []}) is False
    assert monitor.handle_message({"class": "DEVICES", "devices": []}) is False


def test_receivers_follow_hot_plug_and_unplug_and_time_the_wait_for_a_fix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = iter((10.0, 11.0, 12.0, 13.0, 14.0, 15.0))
    monkeypatch.setattr("vibesensor.speed.gps_speed.time.monotonic", lambda: next(clock))
    monitor = _monitor_with({"class": "DEVICES", "devices": []})
    assert (monitor.state.device, monitor.state.fix_wait_since_s) == (None, None)

    monitor.handle_message({"class": "DEVICE", "path": "/dev/ttyACM0", "activated": "2026-10-06"})
    monitor.handle_message({"class": "TPV", "device": "/dev/ttyACM0", "mode": 1})
    # The wait starts when the receiver appears and lasts while it has no fix.
    assert (monitor.state.device, monitor.state.fix_wait_since_s) == ("/dev/ttyACM0", 11.0)

    monitor.handle_message(_tpv(5.0))
    assert (monitor.state.device, monitor.state.fix_wait_since_s) == ("/dev/ttyACM0", None)

    monitor.handle_message({"class": "DEVICE", "path": "/dev/ttyACM0", "activated": 0})
    state = monitor.state
    assert (state.device, state.receivers, state.fix.mode) == (None, (), None)
    assert state.fix_wait_since_s is None


def test_a_disconnect_forgets_the_receiver_but_keeps_the_recorded_history() -> None:
    monitor = _monitor_with(_tpv(10.0, device="/dev/ttyACM0"))

    monitor.mark_disconnected(error="gone", reconnect_delay_s=4.0)

    state = monitor.state
    assert (state.connection_state, state.last_error) == ("disconnected", "gone")
    assert (state.speed, state.device, state.fix.mode) == (None, None, None)
    assert monitor.speed_at(time.monotonic()) == 10.0
