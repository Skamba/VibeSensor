from __future__ import annotations

import asyncio
import shlex
from collections.abc import Sequence
from typing import TYPE_CHECKING

from vibesensor.simulator.sim_scene import cross_corner_coupling, normalize_wheel_slot

if TYPE_CHECKING:
    from vibesensor.simulator.sim_sensor import SimSensor

_DEFAULT_PROFILE_ORDER: tuple[str, ...] = (
    "engine_idle",
    "wheel_imbalance",
    "rear_body",
    "rough_road",
)


def choose_default_profile(index: int) -> str:
    return _DEFAULT_PROFILE_ORDER[index % len(_DEFAULT_PROFILE_ORDER)]


def apply_one_wheel_mild_scenario(sensors: Sequence[SimSensor], fault_wheel: str) -> None:
    target = fault_wheel.strip().lower()
    target_slot = normalize_wheel_slot(target)
    for sensor in sensors:
        normalized_name = sensor.name.strip().lower()
        sensor_slot = normalize_wheel_slot(normalized_name)
        is_fault = normalized_name == target or (
            target_slot is not None and sensor_slot == target_slot
        )
        sensor.scene_mode = "one-wheel-mild"
        if is_fault:
            sensor.profile_name = "wheel_mild_imbalance"
            sensor.scene_gain = 0.78
            sensor.scene_noise_gain = 1.04
            sensor.amp_scale = 1.0
            sensor.noise_scale = 1.04
            sensor.pulse(0.40)
        else:
            coupling = cross_corner_coupling(fault_wheel, sensor.name)
            sensor.profile_name = "wheel_mild_imbalance" if sensor_slot is not None else "rear_body"
            # Keep non-fault sensors active (real coupling), but clearly below fault.
            sensor.scene_gain = 0.30 + 0.20 * coupling
            sensor.scene_noise_gain = 0.96 + 0.12 * coupling
            sensor.amp_scale = 0.58 + 0.30 * coupling
            sensor.noise_scale = 0.96 + 0.06 * coupling


def apply_road_fixed_scenario(sensors: Sequence[SimSensor]) -> None:
    """Apply a deterministic fault-free road scene.

    Unlike the ``road`` scenario, this does NOT start a background randomizer
    loop.  All sensors receive identical, stable gains that produce a mild
    broadband road-noise baseline (no order tones) without stochastic scene
    transitions.
    """
    for sensor in sensors:
        sensor.profile_name = "rough_road"
        sensor.scene_mode = "road-fixed"
        sensor.scene_gain = 0.28
        sensor.scene_noise_gain = 1.02
        sensor.amp_scale = 0.52
        sensor.noise_scale = 1.00


def apply_engine_order_scenario(sensors: Sequence[SimSensor]) -> None:
    """Apply a deterministic engine-order fault, strongest near the engine.

    Every sensor carries the engine tone (it travels through the body), but the
    front-axle sensors sit closest to the engine bay and read it strongest.
    """
    for sensor in sensors:
        slot = normalize_wheel_slot(sensor.name)
        near_engine = slot is not None and slot.startswith("front-")
        sensor.profile_name = "engine_order"
        sensor.scene_mode = "engine-order"
        sensor.scene_gain = 0.74 if near_engine else 0.42
        sensor.scene_noise_gain = 1.02
        sensor.amp_scale = 0.94
        sensor.noise_scale = 0.98


def find_targets(sensors: Sequence[SimSensor], token: str) -> list[SimSensor]:
    target = token.strip().lower()
    if target == "all":
        return list(sensors)
    by_name = [c for c in sensors if c.name.lower() == target]
    if by_name:
        return by_name
    by_id = [c for c in sensors if c.sensor_id.hex() == target]
    if by_id:
        return by_id
    by_mac = [c for c in sensors if c.mac_address == target]
    if by_mac:
        return by_mac
    return []


def apply_command(
    sensors: Sequence[SimSensor],
    line: str,
    stop_event: asyncio.Event,
    profile_names: list[str],
) -> str:
    parts = shlex.split(line)
    if not parts:
        return ""

    cmd = parts[0].lower()
    if cmd in {"quit", "exit"}:
        stop_event.set()
        return "Stopping simulator..."
    if cmd == "help":
        return (
            "Commands: list | profiles | pause <target> | resume <target> | "
            "pulse <target> [strength] | set <target> profile <name> | "
            "set <target> amp <float> | set <target> noise <float> | quit"
        )
    if cmd == "list":
        return "\n".join(c.summary() for c in sensors)
    if cmd == "profiles":
        return "Available profiles: " + ", ".join(profile_names)

    if len(parts) < 2:
        return "Missing target. Try: help"

    targets = find_targets(sensors, parts[1])
    if not targets:
        return f"No sensor matches target: {parts[1]!r}"

    if cmd == "pause":
        for c in targets:
            c.paused = True
        return f"Paused {len(targets)} sensor(s)."

    if cmd == "resume":
        for c in targets:
            c.paused = False
        return f"Resumed {len(targets)} sensor(s)."

    if cmd == "pulse":
        strength = 1.0
        if len(parts) >= 3:
            strength = max(0.1, float(parts[2]))
        for c in targets:
            c.pulse(strength)
        return f"Injected pulse into {len(targets)} sensor(s), strength={strength:.2f}."

    if cmd == "set":
        if len(parts) < 4:
            return "Usage: set <target> profile|amp|noise <value>"
        field = parts[2].lower()
        value = parts[3]

        if field == "profile":
            if value not in profile_names:
                return f"Unknown profile {value!r}. Use: profiles"
            for c in targets:
                c.profile_name = value
            return f"Set profile={value} for {len(targets)} sensor(s)."
        if field == "amp":
            amp = max(0.0, float(value))
            for c in targets:
                c.amp_scale = amp
            return f"Set amp={amp:.2f} for {len(targets)} sensor(s)."
        if field == "noise":
            noise = max(0.0, float(value))
            for c in targets:
                c.noise_scale = noise
            return f"Set noise={noise:.2f} for {len(targets)} sensor(s)."
        return f"Unknown field {field!r}. Use profile|amp|noise"

    return f"Unknown command: {cmd!r}. Try: help"
