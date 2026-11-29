from __future__ import annotations

from vibesensor.simulator.scripted_scenario_models import ScenarioPhase
from vibesensor.simulator.sim_scene import normalize_wheel_slot
from vibesensor.simulator.sim_sensor import SimSensor

__all__ = ["apply_phase", "matches_scripted_target", "target_sensors", "target_specificity"]


def matches_scripted_target(sensor_name: str, target: str) -> bool:
    normalized_sensor = sensor_name.strip().lower().replace("_", "-").replace(" ", "-")
    normalized_target = target.strip().lower().replace("_", "-").replace(" ", "-")
    sensor_slot = normalize_wheel_slot(sensor_name)
    target_slot = normalize_wheel_slot(target)

    if normalized_target == "all":
        return True
    if normalized_target in {"wheels", "wheel"}:
        return sensor_slot is not None
    if normalized_target in {"body", "body-sensors"}:
        return sensor_slot is None
    if normalized_target == "front-axle":
        return sensor_slot is not None and sensor_slot.startswith("front-")
    if normalized_target == "rear-axle":
        return sensor_slot is not None and sensor_slot.startswith("rear-")
    if normalized_target == "left-side":
        return sensor_slot is not None and sensor_slot.endswith("-left")
    if normalized_target == "right-side":
        return sensor_slot is not None and sensor_slot.endswith("-right")
    if normalized_target == normalized_sensor:
        return True
    if target_slot is not None and sensor_slot == target_slot:
        return True
    return False


def target_sensors(sensors: list[SimSensor], target: str) -> list[SimSensor]:
    return [sensor for sensor in sensors if matches_scripted_target(sensor.name, target)]


_GROUP_TARGETS: frozenset[str] = frozenset(
    {
        "wheels",
        "wheel",
        "body",
        "body-sensors",
        "front-axle",
        "rear-axle",
        "left-side",
        "right-side",
    }
)


def target_specificity(target: str) -> int:
    """Rank a scripted target: ``all`` < sensor groups < one named sensor/corner."""
    normalized_target = target.strip().lower().replace("_", "-").replace(" ", "-")
    if normalized_target == "all":
        return 0
    if normalized_target in _GROUP_TARGETS:
        return 1
    return 2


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
