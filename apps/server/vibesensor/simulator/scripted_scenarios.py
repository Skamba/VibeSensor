"""The scripted drives: what each phase does to which sensors.

They are read from ``data/scripted_scenarios/*.yaml``, in the order of its index.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import yaml
from annotated_types import MinLen
from pydantic import ConfigDict, TypeAdapter, ValidationError, with_config

from vibesensor.common.data_files import resolve_static_data_file
from vibesensor.common.units import KMH_TO_MPS
from vibesensor.recording.run_schema import GuidedPhaseName
from vibesensor.simulator.sim_scene import normalize_wheel_slot
from vibesensor.simulator.sim_sensor import SimSensor

__all__ = [
    "SCRIPTED_SCENARIOS",
    "PhaseOverride",
    "PhasePulse",
    "ScenarioPhase",
    "ScriptedScenario",
    "ScriptedScenarioDataError",
    "apply_phase",
    "load_scripted_scenarios",
    "matches_target",
    "phase_speed_kmh",
    "target_sensors",
    "target_specificity",
]


@dataclass(frozen=True, slots=True)
class PhaseOverride:
    """How the sensors matching ``target`` vibrate during a phase."""

    target: str
    profile_name: str
    scene_gain: float
    scene_noise_gain: float
    amp_scale: float
    noise_scale: float


@dataclass(frozen=True, slots=True)
class PhasePulse:
    at_s: float
    target: str
    strength: float


@dataclass(frozen=True, slots=True)
class ScenarioPhase:
    name: str
    duration_s: float
    speed_start_kmh: float
    speed_end_kmh: float
    overrides: Annotated[tuple[PhaseOverride, ...], MinLen(1)]
    pulses: tuple[PhasePulse, ...] = ()
    # The guided test-drive step the driver would mark when this phase starts.
    guided_phase: GuidedPhaseName | None = None
    # The gearbox ratio the engine drives through in this phase (a lower gear);
    # ``None`` keeps the car's own gear, its top gear. Only engine orders follow it.
    gear_ratio: float | None = None
    # The bend the road takes: its radius, positive turning left, negative
    # turning right; ``None`` is straight on.
    turn_radius_m: float | None = None
    # The road's grade (%, uphill positive) the phase drives on; the car gets
    # there along a vertical curve from the grade before.
    grade_pct: float = 0.0

    @property
    def accel_mps2(self) -> float:
        """The phase's steady longitudinal acceleration (its speed changes linearly)."""
        if self.duration_s <= 0:
            return 0.0
        return (self.speed_end_kmh - self.speed_start_kmh) * KMH_TO_MPS / self.duration_s

    @property
    def curvature_1pm(self) -> float:
        return 0.0 if not self.turn_radius_m else 1.0 / self.turn_radius_m


@with_config(ConfigDict(extra="forbid"))
@dataclass(frozen=True, slots=True)
class ScriptedScenario:
    name: str
    description: str
    phases: Annotated[tuple[ScenarioPhase, ...], MinLen(1)]


def phase_speed_kmh(phase: ScenarioPhase, elapsed_s: float) -> float:
    if phase.duration_s <= 0:
        return phase.speed_end_kmh
    ratio = min(max(elapsed_s / phase.duration_s, 0.0), 1.0)
    return phase.speed_start_kmh + ((phase.speed_end_kmh - phase.speed_start_kmh) * ratio)


# -- loading ------------------------------------------------------------------

_INDEX_FILE_NAME = "index.yaml"
_INDEX_ADAPTER = TypeAdapter(dict[str, list[str]])
_SCENARIO_ADAPTER = TypeAdapter(ScriptedScenario)


class ScriptedScenarioDataError(RuntimeError):
    """Raised when bundled scripted-scenario artifacts are missing or invalid."""


def _load_yaml[T](path: Path, adapter: TypeAdapter[T]) -> T:
    try:
        return adapter.validate_python(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ScriptedScenarioDataError(
            f"Could not load scripted scenario resource {path}: {exc}"
        ) from exc


def load_scripted_scenarios(resource_dir: Path | None = None) -> dict[str, ScriptedScenario]:
    if resource_dir is None:
        resource_dir = resolve_static_data_file(f"scripted_scenarios/{_INDEX_FILE_NAME}").parent
    scenarios: dict[str, ScriptedScenario] = {}
    for name in _load_yaml(resource_dir / _INDEX_FILE_NAME, _INDEX_ADAPTER)["scenarios"]:
        path = resource_dir / f"{name}.yaml"
        scenario = _load_yaml(path, _SCENARIO_ADAPTER)
        if scenario.name != name:
            raise ScriptedScenarioDataError(
                f"Scenario file {path} must declare name {name!r}, got {scenario.name!r}"
            )
        scenarios[name] = scenario
    return scenarios


SCRIPTED_SCENARIOS: dict[str, ScriptedScenario] = load_scripted_scenarios()


# -- applying a phase ---------------------------------------------------------

# The sensors a group target takes in, by their wheel slot (``None``: on the body).
_GROUPS: dict[str, Callable[[str | None], bool]] = {
    "wheels": lambda slot: slot is not None,
    "wheel": lambda slot: slot is not None,
    "body": lambda slot: slot is None,
    "body-sensors": lambda slot: slot is None,
    "front-axle": lambda slot: slot is not None and slot.startswith("front-"),
    "rear-axle": lambda slot: slot is not None and slot.startswith("rear-"),
    "left-side": lambda slot: slot is not None and slot.endswith("-left"),
    "right-side": lambda slot: slot is not None and slot.endswith("-right"),
}


def _normalized(name: str) -> str:
    return name.strip().lower().replace("_", "-").replace(" ", "-")


def matches_target(sensor_name: str, target: str) -> bool:
    """Whether *target* (``all``, a sensor group, a name or a corner) takes in the sensor."""
    slot = normalize_wheel_slot(sensor_name)
    key = _normalized(target)
    if key in _GROUPS:
        return _GROUPS[key](slot)
    if key in {"all", _normalized(sensor_name)}:
        return True
    return slot is not None and slot == normalize_wheel_slot(target)


def target_sensors(sensors: list[SimSensor], target: str) -> list[SimSensor]:
    return [sensor for sensor in sensors if matches_target(sensor.name, target)]


def target_specificity(target: str) -> int:
    """Rank a scripted target: ``all`` < sensor groups < one named sensor/corner."""
    key = _normalized(target)
    if key == "all":
        return 0
    return 1 if key in _GROUPS else 2


def apply_phase(sensors: list[SimSensor], scenario_name: str, phase: ScenarioPhase) -> None:
    """Apply a phase's overrides, most specific target last.

    Overrides cascade by specificity rather than file order, so a
    single-corner fault (``rear-left``) is never silently replaced by a
    broader group override that also matches it (``left-side``). File order
    is kept among overrides of equal specificity.
    """
    scene_label = f"scripted:{scenario_name}:{phase.name}"
    for sensor in sensors:
        sensor.scene_mode = scene_label
        sensor.gear_ratio = phase.gear_ratio
        sensor.current_accel_mps2 = phase.accel_mps2
        sensor.current_curvature_1pm = phase.curvature_1pm
        sensor.current_grade_pct = phase.grade_pct
    for override in sorted(phase.overrides, key=lambda item: target_specificity(item.target)):
        for sensor in target_sensors(sensors, override.target):
            sensor.profile_name = override.profile_name
            sensor.scene_gain = override.scene_gain
            sensor.scene_noise_gain = override.scene_noise_gain
            sensor.amp_scale = override.amp_scale
            sensor.noise_scale = override.noise_scale
