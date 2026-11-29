"""Registry identity, runtime naming, and deduplication contracts."""

from __future__ import annotations

from test_support.runtime_lifecycle import (
    FakeAckMessage as _FakeAckMessage,
)
from test_support.runtime_lifecycle import (
    FakeDataMessage as _FakeDataMessage,
)
from test_support.runtime_lifecycle import (
    FakeHelloMessage as _FakeHelloMessage,
)
from test_support.runtime_lifecycle import (
    build_registry as _build_registry,
)
from test_support.runtime_lifecycle import (
    make_hello_message as _make_hello_message,
)

from vibesensor.ingest.registry import SensorRegistry
from vibesensor.ingest.sensor_payloads import snapshot_for_api


def test_registry_accepts_protocol_shaped_messages() -> None:
    registry = SensorRegistry()
    sensor_id = bytes.fromhex("aabbccddeeff")
    hello = _FakeHelloMessage(
        sensor_id=sensor_id,
        control_port=9010,
        sample_rate_hz=800,
        name="node-1",
        firmware_version="fw",
    )
    registry.update_from_hello(hello, ("10.4.0.2", 9010), now=1.0)

    result = registry.update_from_data(
        _FakeDataMessage(sensor_id=sensor_id, seq=5, t0_us=10, sample_count=200),
        ("10.4.0.2", 50000),
        now=2.0,
    )
    registry.update_from_ack(
        _FakeAckMessage(sensor_id=sensor_id, cmd_seq=77, status=1),
        now=3.0,
    )

    record = registry.get("aabbccddeeff")
    assert record is not None
    assert result.is_duplicate is False
    assert record.frames_total == 1


def test_registry_hello_uses_advertised_control_port() -> None:
    registry = _build_registry()
    hello = _make_hello_message(
        control_port=9010,
        name="node",
        firmware_version="fw",
        frame_samples=200,
    )
    registry.update_from_hello(hello, ("10.4.0.2", 54321), now=1.0)

    record = registry.get("aabbccddeeff")
    assert record is not None
    assert record.control_addr == ("10.4.0.2", 9010)

    row = snapshot_for_api(registry, now=1.0)[0]
    assert row["frame_samples"] == 200


def test_registry_remove_sensor_forgets_the_record() -> None:
    registry = SensorRegistry()
    registry.update_from_hello(_make_hello_message(), ("10.4.0.2", 9010), now=1.0)

    assert registry.remove_sensor("aabbccddeeff") is True
    assert registry.remove_sensor("aabbccddeeff") is False
    assert snapshot_for_api(registry, now=1.0) == []


def test_registry_name_is_the_advertised_name_or_a_default() -> None:
    registry = SensorRegistry()
    registry.update_from_hello(_make_hello_message(name="node-1"), ("10.4.0.2", 9010), now=1.0)
    registry.update_from_hello(
        _make_hello_message("001122334455", name=""), ("10.4.0.3", 9010), now=1.0
    )

    rows = {row["id"]: row for row in snapshot_for_api(registry, now=1.0)}

    assert rows["aabbccddeeff"]["name"] == "node-1"
    assert rows["001122334455"]["name"] == "sensor-4455"
    assert rows["aabbccddeeff"]["location_code"] == ""


# ---------------------------------------------------------------------------
# Deduplication tests (R3)
# ---------------------------------------------------------------------------
