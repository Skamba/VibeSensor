"""Verify registry lookups return point-in-time copies that callers cannot mutate through."""

from __future__ import annotations

from vibesensor.ingest.protocol_messages import HelloMessage
from vibesensor.ingest.registry import SensorRegistry


def _make_registry_with_sensor() -> tuple[SensorRegistry, str]:
    registry = SensorRegistry()
    sensor_id = "aabbccddeeff"
    registry.update_from_hello(
        HelloMessage(
            sensor_id=bytes.fromhex(sensor_id),
            control_port=9010,
            sample_rate_hz=800,
            name="node-1",
            firmware_version="fw-1",
            frame_samples=200,
        ),
        ("10.4.0.2", 9010),
        now=1.0,
        now_mono=1.0,
    )
    return registry, sensor_id


def test_registry_get_returns_detached_copy() -> None:
    registry, sensor_id = _make_registry_with_sensor()

    record = registry.get(sensor_id)

    assert record is not None
    assert record.control_addr == ("10.4.0.2", 9010)
    record.name = "mutated"
    current = registry.get(sensor_id)
    assert current is not None
    assert current.name == "node-1"


def test_registry_get_returns_point_in_time_snapshot() -> None:
    registry, sensor_id = _make_registry_with_sensor()

    first = registry.get(sensor_id)
    assert first is not None

    registry.set_name(sensor_id, "renamed-node")
    registry.set_location(sensor_id, "front-left")

    second = registry.get(sensor_id)
    assert second is not None

    assert first.name == "node-1"
    assert first.location_code == ""
    assert second.name == "renamed-node"
    assert second.location_code == "front-left"
