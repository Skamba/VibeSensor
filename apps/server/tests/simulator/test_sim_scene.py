"""Road-scene controller coverage for single-active simulator behavior."""

from __future__ import annotations

from test_support.sim_sensors import FakeSimSensor

from vibesensor.simulator.sim_scene import RoadSceneController


def test_single_active_keeps_non_active_sensors_alive() -> None:
    sensors = [
        FakeSimSensor("front-left"),
        FakeSimSensor("front-right"),
        FakeSimSensor("rear-left"),
        FakeSimSensor("rear-right"),
    ]
    controller = RoadSceneController(sensors)

    controller._apply_single_active()

    active_sensors = [sensor for sensor in sensors if sensor.profile_name == "wheel_mild_imbalance"]
    assert len(active_sensors) == 1
    for sensor in [sensor for sensor in sensors if sensor.profile_name != "wheel_mild_imbalance"]:
        assert sensor.scene_gain >= 0.35
