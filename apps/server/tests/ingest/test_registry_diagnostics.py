"""SensorRegistry transport-error counters, data-loss aggregation, and snapshot assembly."""

from __future__ import annotations

from test_support.runtime_lifecycle import (
    make_data_message,
    make_hello_message,
)

from vibesensor.ingest.registry import SensorRegistry

_ADDR = ("10.4.0.2", 9010)


def test_note_parse_error_normalizes_sensor_and_invalid_queue_drops_are_ignored() -> None:
    registry = SensorRegistry()

    registry.note_parse_error("AABBCCDDEEFF")
    registry.note_server_queue_drop("AA:BB:CC:DD:EE:FF")
    registry.note_server_queue_drop(None)
    registry.note_server_queue_drop("not-a-sensor-id")

    record = registry.get("aabbccddeeff")
    assert record is not None
    assert record.parse_errors == 1
    assert record.server_queue_drops == 1
    assert registry.data_loss_snapshot()["tracked_sensors"] == 1


def test_data_loss_snapshot_aggregates_counters_and_affected_sensors() -> None:
    registry = SensorRegistry()
    alpha = make_hello_message("001122334455", name="alpha", queue_overflow_drops=3)
    registry.update_from_hello(alpha, _ADDR, now=1.0, now_mono=1.0)
    registry.update_from_data(make_data_message(alpha.sensor_id, 1, 1_000), _ADDR, now_mono=1.1)
    registry.update_from_data(make_data_message(alpha.sensor_id, 4, 2_000), _ADDR, now_mono=1.2)
    registry.note_server_queue_drop("001122334455")
    registry.note_parse_error("aabbccddeeff")
    registry.note_parse_error("aabbccddeeff")
    registry.note_parse_error("aabbccddeeff")
    registry.note_parse_error("aabbccddeeff")
    gamma = make_hello_message("112233445566", name="gamma")
    registry.update_from_hello(gamma, _ADDR, now=1.0, now_mono=1.0)

    assert registry.data_loss_snapshot() == {
        "tracked_sensors": 3,
        "affected_sensors": 2,
        "frames_dropped": 2,
        "queue_overflow_drops": 3,
        "server_queue_drops": 1,
        "parse_errors": 4,
    }


def test_sensor_snapshots_use_given_clocks() -> None:
    registry = SensorRegistry(live_ttl_seconds=10.0, retention_ttl_seconds=30.0)
    hello = make_hello_message("aabbccddeeff")
    registry.update_from_hello(hello, _ADDR, now=1000.0, now_mono=100.0)

    snapshots = registry.sensor_snapshots(
        now=1002.5,
        now_mono=102.5,
    )

    assert len(snapshots) == 1
    assert snapshots[0].sensor_id == "aabbccddeeff"
    assert snapshots[0].connected is True
    assert snapshots[0].last_seen_age_ms == 2500


def test_a_sensor_known_only_from_bad_datagrams_is_evicted_after_retention() -> None:
    """One stray or version-mismatched datagram must not leave a permanent
    'disconnected sensor' in the sensor list and the data-loss counts."""
    registry = SensorRegistry(live_ttl_seconds=10.0, retention_ttl_seconds=120.0)
    registry.note_parse_error("112233445566")
    record = registry.get("112233445566")
    assert record is not None and record.parse_errors == 1
    noted_at = record.last_error_mono

    assert registry.evict_stale(now_mono=noted_at + 60.0) == []
    assert registry.evict_stale(now_mono=noted_at + 121.0) == ["112233445566"]
    assert registry.get("112233445566") is None
    assert registry.data_loss_snapshot()["tracked_sensors"] == 0
