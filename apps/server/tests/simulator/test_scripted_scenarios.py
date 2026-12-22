"""Coverage for scripted multi-phase simulator scenarios."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

import pytest
from test_support.sim_sensors import FakeSimSensor

from vibesensor.simulator.profiles import PROFILE_LIBRARY
from vibesensor.simulator.scripted_run import ScriptedDrive
from vibesensor.simulator.scripted_scenarios import (
    SCRIPTED_SCENARIOS,
    PhaseOverride,
    PhasePulse,
    ScenarioPhase,
    ScriptedScenario,
    apply_phase,
)


def _make_sensors() -> list[FakeSimSensor]:
    return [
        FakeSimSensor("front-left"),
        FakeSimSensor("front-right"),
        FakeSimSensor("rear-left"),
        FakeSimSensor("rear-right"),
        FakeSimSensor("trunk"),
    ]


def test_scripted_scenarios_use_known_profiles() -> None:
    for scenario in SCRIPTED_SCENARIOS.values():
        for phase in scenario.phases:
            for override in phase.overrides:
                assert override.profile_name in PROFILE_LIBRARY, (scenario.name, phase.name)


def test_fault_free_scenario_injects_no_tones() -> None:
    for phase in SCRIPTED_SCENARIOS["pothole-recovery-loop"].phases:
        for override in phase.overrides:
            profile = PROFILE_LIBRARY[override.profile_name]
            assert not profile.tones and not profile.order_tones, (phase.name, override.target)


def test_scripted_scenarios_include_explicit_steady_speed_hold_phases() -> None:
    assert all(
        any(phase.speed_start_kmh == phase.speed_end_kmh for phase in scenario.phases)
        for scenario in SCRIPTED_SCENARIOS.values()
    )


def test_accel_front_left_surge_phase_targets_front_left_and_body_sensors() -> None:
    sensors = _make_sensors()
    phase = SCRIPTED_SCENARIOS["accel-front-left-surge"].phases[1]

    apply_phase(sensors, "accel-front-left-surge", phase)

    front_left = next(sensor for sensor in sensors if sensor.name == "front-left")
    front_right = next(sensor for sensor in sensors if sensor.name == "front-right")
    trunk = next(sensor for sensor in sensors if sensor.name == "trunk")

    assert front_left.profile_name == "wheel_imbalance"
    assert front_left.scene_gain > front_right.scene_gain
    assert trunk.profile_name == "rear_body"
    assert all(
        sensor.scene_mode == "scripted:accel-front-left-surge:surge-window" for sensor in sensors
    )


_OVERRIDE = PhaseOverride(
    target="all",
    profile_name="rough_road",
    scene_gain=0.3,
    scene_noise_gain=1.0,
    amp_scale=0.6,
    noise_scale=1.0,
)


class _Server:
    """The server's side of a drive: what it was told, failing or slow when asked to be."""

    def __init__(self, *, failures: int = 0, mark_takes_s: float = 0.0) -> None:
        self.failures = failures
        self.mark_takes_s = mark_takes_s
        self.started = time.monotonic()
        self.speeds: list[float] = []
        self.marks: list[tuple[str | None, float]] = []

    def type_in_speed(self, speed_kmh: float) -> float:
        self.speeds.append(speed_kmh)
        if len(self.speeds) <= self.failures:
            raise TimeoutError("timed out")
        return speed_kmh

    def mark_guided_phase(self, phase: str | None) -> None:
        self.marks.append((phase, time.monotonic() - self.started))
        time.sleep(self.mark_takes_s)


async def _drive(
    server: _Server,
    *phases: ScenarioPhase,
    until: Callable[[], bool],
    sensors: list[FakeSimSensor] | None = None,
    gps_feed: bool = False,
) -> list[FakeSimSensor]:
    """Drive *phases* round and round until *until* holds."""
    sensors = sensors or _make_sensors()
    drive = ScriptedDrive(
        sensors,
        ScriptedScenario(name="test", description="", phases=phases),
        server,
        gps_feed=gps_feed,
        speed_update_period_s=0.01,
    )
    stop_event = asyncio.Event()
    task = asyncio.create_task(drive.run(stop_event))
    async with asyncio.timeout(15.0):
        while not until() and not task.done():
            await asyncio.sleep(0.005)
    stop_event.set()
    await task
    return sensors


async def test_a_drive_advances_the_speed_and_fires_its_pulses() -> None:
    server = _Server()
    sensors = _make_sensors()
    burst = ScenarioPhase(
        "burst",
        0.05,
        20.0,
        50.0,
        (_OVERRIDE,),
        pulses=(PhasePulse(at_s=0.02, target="front-left", strength=0.4),),
    )

    await _drive(
        server,
        burst,
        sensors=sensors,
        until=lambda: bool(sensors[0].pulses) and max(server.speeds, default=0.0) >= 45.0,
    )

    assert 0.4 in sensors[0].pulses
    assert not any(sensor.pulses for sensor in sensors[1:])
    assert max(server.speeds) >= 45.0


async def test_a_speed_the_server_did_not_take_is_sent_again(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One slow server response must not freeze the server's speed for the run."""
    server = _Server(failures=2)

    sensors = await _drive(
        server,
        ScenarioPhase("hold", 5.0, 60.0, 60.0, (_OVERRIDE,)),
        until=lambda: len(server.speeds) >= 3,
    )

    assert server.speeds == [60.0, 60.0, 60.0]
    assert sensors[0].current_speed_kmh == 60.0
    output = capsys.readouterr().out
    assert output.count("update failed, retrying: TimeoutError: timed out") == 1
    assert output.count("speed sync restored") == 1


async def test_the_speed_is_not_typed_in_when_a_gps_feed_reports_it() -> None:
    server = _Server()
    sensors = _make_sensors()

    await _drive(
        server,
        ScenarioPhase("hold", 5.0, 18.0, 18.0, (_OVERRIDE,)),
        sensors=sensors,
        gps_feed=True,
        until=lambda: sensors[0].current_speed_kmh == 18.0,
    )

    assert server.speeds == []


async def test_a_drive_without_guided_steps_marks_none() -> None:
    server = _Server()

    await _drive(
        server,
        ScenarioPhase("hold", 0.01, 60.0, 60.0, (_OVERRIDE,)),
        until=lambda: len(server.speeds) >= 2,
    )

    assert server.marks == []


async def test_the_unguided_end_of_a_guided_drive_ends_the_last_step() -> None:
    server = _Server()

    await _drive(
        server,
        ScenarioPhase("sweep", 0.02, 50.0, 90.0, (_OVERRIDE,), guided_phase="sweep"),
        ScenarioPhase("coast", 0.02, 90.0, 70.0, (_OVERRIDE,), guided_phase="coast_down"),
        ScenarioPhase("cool-down", 0.02, 70.0, 70.0, (_OVERRIDE,)),
        until=lambda: len(server.marks) >= 3,
    )

    assert [phase for phase, _ in server.marks[:3]] == ["sweep", "coast_down", None]


async def test_a_slow_guided_step_marker_marks_each_step_once_and_never_stretches_the_drive() -> (
    None
):
    # A loaded server takes 0.6 s to take each mark. The drive keeps its script:
    # four 0.4 s phases still take 1.6 s, and the brake step is marked once, as
    # the driver taps it, not at each of its phases.
    server = _Server(mark_takes_s=0.6)

    await _drive(
        server,
        ScenarioPhase("sweep", 0.4, 50.0, 90.0, (_OVERRIDE,), guided_phase="sweep"),
        ScenarioPhase("slow-down", 0.4, 90.0, 80.0, (_OVERRIDE,), guided_phase="brake"),
        ScenarioPhase("stop", 0.4, 80.0, 20.0, (_OVERRIDE,), guided_phase="brake"),
        ScenarioPhase("speed-up", 0.4, 20.0, 80.0, (_OVERRIDE,), guided_phase="brake"),
        until=lambda: len(server.marks) >= 3,
    )

    assert [phase for phase, _ in server.marks] == ["sweep", "brake", "sweep"]
    # The second pass starts on schedule at 1.6 s. Starting each phase after
    # its mark made that 2.8 s (and marking every phase, 4 s), so the bound
    # leaves a loaded machine a second of slack.
    assert server.marks[2][1] < 2.6
