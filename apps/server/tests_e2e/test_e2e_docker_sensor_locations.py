"""Docker E2E tests for sensor location assignment edge cases."""

from __future__ import annotations

import pytest

from tests_e2e._docker_edge_helpers import _simulate
from tests_e2e.e2e_helpers import (
    api_json,
    registered_sensor_ids,
    remove_all_sensors,
    sim_sensor_ids,
)

pytestmark = pytest.mark.e2e


def _register_two_sim_sensors(e2e_env: dict[str, str]) -> tuple[str, str]:
    base = e2e_env["base_url"]
    remove_all_sensors(base)
    _simulate(e2e_env, duration=2.0, count=2, names="front-left,front-right")
    c1, c2 = sim_sensor_ids(2)
    assert registered_sensor_ids(base) >= {c1, c2}
    return c1, c2


def test_sensor_location_invalid_input_matrix(e2e_env: dict[str, str]) -> None:
    base = e2e_env["base_url"]
    c1, c2 = _register_two_sim_sensors(e2e_env)
    try:
        api_json(
            base,
            "/api/sensors/not-a-sensor/location",
            method="POST",
            body={"location_code": "front_left_wheel"},
            expected_status=400,
        )
        api_json(
            base,
            "/api/sensors/025a000000ff/location",
            method="POST",
            body={"location_code": "front_left_wheel"},
            expected_status=404,
        )
        api_json(
            base,
            f"/api/sensors/{c1}/location",
            method="POST",
            body={"location_code": "nowhere"},
            expected_status=400,
        )

        api_json(
            base,
            f"/api/sensors/{c1}/location",
            method="POST",
            body={"location_code": "front_left_wheel"},
        )
        api_json(
            base,
            f"/api/sensors/{c2}/location",
            method="POST",
            body={"location_code": "front_right_wheel"},
        )
        api_json(
            base,
            f"/api/sensors/{c2}/location",
            method="POST",
            body={"location_code": "front_left_wheel"},
            expected_status=409,
        )
    finally:
        remove_all_sensors(base)


def test_location_reassignment_releases_previous_slot(e2e_env: dict[str, str]) -> None:
    base = e2e_env["base_url"]
    c1, c2 = _register_two_sim_sensors(e2e_env)
    try:
        api_json(
            base,
            f"/api/sensors/{c1}/location",
            method="POST",
            body={"location_code": "front_left_wheel"},
        )
        api_json(
            base,
            f"/api/sensors/{c2}/location",
            method="POST",
            body={"location_code": "front_right_wheel"},
        )
        api_json(
            base,
            f"/api/sensors/{c1}/location",
            method="POST",
            body={"location_code": "rear_left_wheel"},
        )
        moved = api_json(
            base,
            f"/api/sensors/{c2}/location",
            method="POST",
            body={"location_code": "front_left_wheel"},
        )
        assert moved["location_code"] == "front_left_wheel"

        sensors_after_move = {
            str(sensor["id"]): sensor["location_code"]
            for sensor in api_json(base, "/api/sensors")["sensors"]
        }
        assert sensors_after_move[c1] == "rear_left_wheel"
        assert sensors_after_move[c2] == "front_left_wheel"
    finally:
        remove_all_sensors(base)
