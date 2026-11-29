from __future__ import annotations

import random
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vibesensor.simulator.sim_sensor import SimSensor

__all__ = ["RoadSceneController"]

_WHEEL_SLOT_ALIASES: dict[str, str] = {
    "fl": "front-left",
    "fr": "front-right",
    "rl": "rear-left",
    "rr": "rear-right",
}


def normalize_wheel_slot(name: str) -> str | None:
    normalized = name.strip().lower().replace("_", "-").replace(" ", "-")
    if normalized in _WHEEL_SLOT_ALIASES:
        return _WHEEL_SLOT_ALIASES[normalized]
    axle = "front" if "front" in normalized else "rear" if "rear" in normalized else None
    side = "left" if "left" in normalized else "right" if "right" in normalized else None
    if axle and side:
        return f"{axle}-{side}"
    return None


def cross_corner_coupling(source_name: str, sink_name: str) -> float:
    source = normalize_wheel_slot(source_name)
    sink = normalize_wheel_slot(sink_name)
    if source is None or sink is None:
        return 0.34
    if source == sink:
        return 1.0
    source_axle, source_side = source.split("-", maxsplit=1)
    sink_axle, sink_side = sink.split("-", maxsplit=1)
    if source_side == sink_side and source_axle != sink_axle:
        return 0.52
    if source_axle == sink_axle and source_side != sink_side:
        return 0.48
    return 0.40


class RoadSceneController:
    def __init__(self, sensors: list[SimSensor]):
        self.sensors = sensors
        self.rng = random.Random(2026)

    @staticmethod
    def _baseline_profile(name: str) -> str:
        normalized = name.strip().lower()
        if "rear" in normalized or "trunk" in normalized:
            return "rear_body"
        return "rough_road"

    def _apply_quiet(self) -> None:
        for sensor in self.sensors:
            sensor.scene_mode = "quiet"
            sensor.profile_name = self._baseline_profile(sensor.name)
            sensor.scene_gain = self.rng.uniform(0.18, 0.30)
            sensor.scene_noise_gain = self.rng.uniform(0.88, 1.04)
            sensor.amp_scale = self.rng.uniform(0.36, 0.55)
            sensor.noise_scale = self.rng.uniform(0.94, 1.08)

    def _apply_single_active(self) -> None:
        active_idx = self.rng.randrange(0, len(self.sensors))
        active_name = self.sensors[active_idx].name
        for i, sensor in enumerate(self.sensors):
            sensor.scene_mode = "single"
            coupling = cross_corner_coupling(active_name, sensor.name)
            if i == active_idx:
                sensor.profile_name = "wheel_mild_imbalance"
                sensor.scene_gain = self.rng.uniform(0.78, 1.05)
                sensor.scene_noise_gain = self.rng.uniform(0.98, 1.14)
                sensor.amp_scale = self.rng.uniform(0.90, 1.08)
                sensor.noise_scale = self.rng.uniform(1.00, 1.12)
                sensor.pulse(self.rng.uniform(0.28, 0.85))
            else:
                sensor.profile_name = self._baseline_profile(sensor.name)
                sensor.scene_gain = self.rng.uniform(0.28, 0.40) + 0.18 * coupling
                sensor.scene_noise_gain = self.rng.uniform(0.92, 1.08) + 0.06 * coupling
                sensor.amp_scale = self.rng.uniform(0.52, 0.70) + 0.22 * coupling
                sensor.noise_scale = self.rng.uniform(0.95, 1.06)

    def _apply_all_active(self) -> None:
        pulse_strength = self.rng.uniform(0.22, 0.60)
        for sensor in self.sensors:
            sensor.scene_mode = "all"
            sensor.profile_name = self._baseline_profile(sensor.name)
            sensor.scene_gain = self.rng.uniform(0.48, 0.74)
            sensor.scene_noise_gain = self.rng.uniform(0.94, 1.14)
            sensor.amp_scale = self.rng.uniform(0.70, 0.94)
            sensor.noise_scale = self.rng.uniform(0.98, 1.12)
            sensor.pulse(pulse_strength * self.rng.uniform(0.90, 1.10))

    def _apply_all_sync_event(self) -> None:
        # Synchronized moderate road impact on every sensor (broadband, no order tones).
        pulse_strength = self.rng.uniform(0.25, 0.55)
        for sensor in self.sensors:
            sensor.scene_mode = "all-sync"
            sensor.profile_name = self._baseline_profile(sensor.name)
            sensor.scene_gain = self.rng.uniform(0.52, 0.80)
            sensor.scene_noise_gain = self.rng.uniform(0.92, 1.12)
            sensor.amp_scale = self.rng.uniform(0.76, 0.98)
            sensor.noise_scale = self.rng.uniform(0.98, 1.10)
            sensor.pulse(pulse_strength * self.rng.uniform(0.90, 1.10))

    def _apply_highway_100_sync(self) -> None:
        # A synchronized event around 100 km/h across all sensors.
        pulse_strength = self.rng.uniform(0.20, 0.50)
        for sensor in self.sensors:
            sensor.scene_mode = "highway100-sync"
            sensor.profile_name = (
                "wheel_mild_imbalance"
                if normalize_wheel_slot(sensor.name) is not None
                else "rear_body"
            )
            sensor.scene_gain = self.rng.uniform(0.54, 0.78)
            sensor.scene_noise_gain = self.rng.uniform(0.90, 1.08)
            sensor.amp_scale = self.rng.uniform(0.78, 1.00)
            sensor.noise_scale = self.rng.uniform(0.96, 1.08)
            sensor.pulse(pulse_strength * self.rng.uniform(0.85, 1.15))

    def next_scene(self) -> tuple[str, float]:
        mode = self.rng.choices(
            ["quiet", "single", "all", "all_sync", "highway100"],
            weights=[0.26, 0.24, 0.22, 0.16, 0.12],
            k=1,
        )[0]
        if mode == "quiet":
            self._apply_quiet()
            return mode, self.rng.uniform(5.0, 10.0)
        if mode == "single":
            self._apply_single_active()
            return mode, self.rng.uniform(4.5, 9.0)
        if mode == "all_sync":
            self._apply_all_sync_event()
            return mode, self.rng.uniform(2.4, 4.8)
        if mode == "highway100":
            self._apply_highway_100_sync()
            return mode, self.rng.uniform(3.2, 6.4)
        self._apply_all_active()
        return mode, self.rng.uniform(4.0, 8.0)
