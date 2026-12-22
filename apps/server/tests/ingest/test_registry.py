"""Registry identity, runtime naming, and deduplication contracts."""

from __future__ import annotations

from test_support.runtime_lifecycle import (
    build_registry as _build_registry,
)
from test_support.runtime_lifecycle import (
    make_hello_message as _make_hello_message,
)

from vibesensor.ingest.registry import SensorRegistry
from vibesensor.ingest.sensor_payloads import snapshot_for_api


def test_registry_hello_uses_advertised_control_port() -> None:
    registry = _build_registry()
    hello = _make_hello_message(
        control_port=9010,
        name="node",
        firmware_version="fw",
        frame_samples=200,
    )
    registry.update_from_hello(hello, ("10.4.0.2", 54321))

    record = registry.get("aabbccddeeff")
    assert record is not None
    assert record.control_addr == ("10.4.0.2", 9010)

    row = snapshot_for_api(registry)[0]
    assert row["frame_samples"] == 200


def test_registry_remove_sensor_forgets_the_record() -> None:
    registry = SensorRegistry()
    registry.update_from_hello(_make_hello_message(), ("10.4.0.2", 9010))

    assert registry.remove_sensor("aabbccddeeff") is True
    assert registry.remove_sensor("aabbccddeeff") is False
    assert snapshot_for_api(registry) == []


def test_registry_name_is_the_advertised_name_or_a_default() -> None:
    registry = SensorRegistry()
    registry.update_from_hello(_make_hello_message(name="node-1"), ("10.4.0.2", 9010))
    registry.update_from_hello(_make_hello_message("001122334455", name=""), ("10.4.0.3", 9010))

    rows = {row["id"]: row for row in snapshot_for_api(registry)}

    assert rows["aabbccddeeff"]["name"] == "node-1"
    assert rows["001122334455"]["name"] == "sensor-4455"
    assert rows["aabbccddeeff"]["location_code"] == ""


def test_registry_get_returns_a_point_in_time_copy() -> None:
    registry = _build_registry()
    registry.update_from_hello(_make_hello_message(name="node-1"), ("10.4.0.2", 9010))

    before = registry.get("aabbccddeeff")
    registry.update_from_hello(_make_hello_message(name="renamed"), ("10.4.0.2", 9010))
    after = registry.get("aabbccddeeff")

    assert before is not None and after is not None
    assert (before.name, after.name) == ("node-1", "renamed")
