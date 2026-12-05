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


def _assign(base: str, sensor_id: str, code: str, *, expected_status: int = 200) -> dict:
    return api_json(
        base,
        f"/api/sensors/{sensor_id}/location",
        method="POST",
        body={"location_code": code},
        expected_status=expected_status,
    )


def test_locations_of_registered_sensors_reject_bad_input_and_conflicts_and_free_on_reassignment(
    e2e_env: dict[str, str],
) -> None:
    base = e2e_env["base_url"]
    remove_all_sensors(base)
    _simulate(e2e_env, duration=2.0, count=2, names="front-left,front-right")
    c1, c2 = sim_sensor_ids(2)
    assert registered_sensor_ids(base) >= {c1, c2}
    try:
        # Invalid input.
        _assign(base, "not-a-sensor", "front_left_wheel", expected_status=400)
        _assign(base, "025a000000ff", "front_left_wheel", expected_status=404)
        _assign(base, c1, "nowhere", expected_status=400)

        # A taken location is refused.
        _assign(base, c1, "front_left_wheel")
        _assign(base, c2, "front_right_wheel")
        _assign(base, c2, "front_left_wheel", expected_status=409)

        # Moving a sensor frees its previous location for another one.
        _assign(base, c1, "rear_left_wheel")
        moved = _assign(base, c2, "front_left_wheel")
        assert moved["location_code"] == "front_left_wheel"

        sensors_after_move = {
            str(sensor["id"]): sensor["location_code"]
            for sensor in api_json(base, "/api/sensors")["sensors"]
        }
        assert sensors_after_move[c1] == "rear_left_wheel"
        assert sensors_after_move[c2] == "front_left_wheel"
    finally:
        remove_all_sensors(base)
