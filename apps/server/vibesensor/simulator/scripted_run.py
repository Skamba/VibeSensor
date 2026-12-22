"""Drives a scripted scenario in real time, round and round until stopped."""

from __future__ import annotations

import asyncio

from vibesensor.simulator.scripted_scenarios import (
    ScenarioPhase,
    ScriptedScenario,
    apply_phase,
    phase_speed_kmh,
    target_sensors,
)
from vibesensor.simulator.server_http import SimServer
from vibesensor.simulator.sim_sensor import SimSensor

__all__ = ["ScriptedDrive"]

_NOT_MARKED = object()


class ScriptedDrive:
    """Follows the script with the sensors, and tells the server what the driver would.

    With *gps_feed* the simulated GPS receiver reports the sensors' speed.
    Without it the speed is typed in on the server. An update the server did
    not take is repeated on the next tick: the simulated tones always follow
    the scripted speed, so giving up after one slow response would leave the
    server analysing them against a frozen speed for the rest of the scenario.
    """

    def __init__(
        self,
        sensors: list[SimSensor],
        scenario: ScriptedScenario,
        server: SimServer,
        *,
        gps_feed: bool,
        speed_update_period_s: float = 0.5,
    ) -> None:
        self._sensors = sensors
        self._scenario = scenario
        self._server = server
        self._gps_feed = gps_feed
        self._speed_update_period_s = speed_update_period_s
        self._speed_sync_failing = False
        # The step the server was last told of: a driver taps each step once.
        self._marked: object = _NOT_MARKED

    async def run(self, stop_event: asyncio.Event) -> None:
        # Each phase starts when the one before it was scripted to end, so a slow
        # server response never stretches the drive.
        phase_start = asyncio.get_running_loop().time()
        cycle = 0
        while not stop_event.is_set():
            cycle += 1
            print(
                f"[scenario] scripted={self._scenario.name} cycle={cycle} "
                f"phases={len(self._scenario.phases)}"
            )
            for phase in self._scenario.phases:
                if stop_event.is_set():
                    return
                await self._drive_phase(phase, phase_start, stop_event)
                phase_start += phase.duration_s

    async def _drive_phase(
        self, phase: ScenarioPhase, started: float, stop_event: asyncio.Event
    ) -> None:
        apply_phase(self._sensors, self._scenario.name, phase)
        print(
            f"[scenario] phase={phase.name} "
            f"speed={phase.speed_start_kmh:.1f}->{phase.speed_end_kmh:.1f}km/h "
            f"duration={phase.duration_s:.1f}s"
        )
        await self._mark_guided_phase(phase)
        pending_pulses = sorted(phase.pulses, key=lambda pulse: pulse.at_s)
        reported_kmh: float | None = None
        while not stop_event.is_set():
            elapsed_s = asyncio.get_running_loop().time() - started
            while pending_pulses and elapsed_s >= pending_pulses[0].at_s:
                pulse = pending_pulses.pop(0)
                for sensor in target_sensors(self._sensors, pulse.target):
                    sensor.pulse(pulse.strength)
            speed_kmh = phase_speed_kmh(phase, elapsed_s)
            remaining_s = phase.duration_s - elapsed_s
            if reported_kmh is None or abs(speed_kmh - reported_kmh) >= 0.5 or remaining_s <= 0:
                reported_kmh = speed_kmh if await self._apply_speed(speed_kmh) else None
            if remaining_s <= 0:
                return
            await asyncio.sleep(min(self._speed_update_period_s, remaining_s))

    async def _mark_guided_phase(self, phase: ScenarioPhase) -> None:
        guided = any(step.guided_phase is not None for step in self._scenario.phases)
        if not guided or phase.guided_phase == self._marked:
            return
        try:
            await asyncio.to_thread(self._server.mark_guided_phase, phase.guided_phase)
        except (OSError, ValueError) as exc:
            print(f"[scenario] guided phase marker failed: {type(exc).__name__}: {exc}")
        else:
            self._marked = phase.guided_phase

    async def _apply_speed(self, speed_kmh: float) -> bool:
        """Drive at *speed_kmh*; false when the server did not take it."""
        for sensor in self._sensors:
            sensor.current_speed_kmh = speed_kmh
        if self._gps_feed:
            return True
        try:
            await asyncio.to_thread(self._server.type_in_speed, speed_kmh)
        except (OSError, ValueError) as exc:
            if not self._speed_sync_failing:
                print(
                    "[scenario] speed sync HTTP update failed, retrying: "
                    f"{type(exc).__name__}: {exc}"
                )
            self._speed_sync_failing = True
            return False
        if self._speed_sync_failing:
            print("[scenario] speed sync restored")
        self._speed_sync_failing = False
        return True
