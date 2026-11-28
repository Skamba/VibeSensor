"""Road-scene controller coverage for single-active simulator behavior."""

from __future__ import annotations

from test_support.sim_clients import FakeSimClient

from vibesensor.simulator.sim_scene import RoadSceneController


def test_single_active_keeps_non_active_clients_alive() -> None:
    clients = [
        FakeSimClient("front-left"),
        FakeSimClient("front-right"),
        FakeSimClient("rear-left"),
        FakeSimClient("rear-right"),
    ]
    controller = RoadSceneController(clients)

    controller._apply_single_active()

    active_clients = [client for client in clients if client.profile_name == "wheel_mild_imbalance"]
    assert len(active_clients) == 1
    for client in [client for client in clients if client.profile_name != "wheel_mild_imbalance"]:
        assert client.scene_gain >= 0.35
