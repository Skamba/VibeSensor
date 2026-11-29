"""Tests for the SensorLivenessPolicy live/retained/stale windows."""

from __future__ import annotations

from vibesensor.ingest.registry import SensorLivenessPolicy, SensorRecord


def _make_record(
    sensor_id: str,
    *,
    last_seen_mono: float,
) -> SensorRecord:
    return SensorRecord(
        sensor_id=sensor_id,
        name=f"Sensor-{sensor_id[:4]}",
        last_seen_mono=last_seen_mono,
    )


def test_policy_clamps_retention_ttl_to_live_ttl() -> None:
    policy = SensorLivenessPolicy(live_ttl_seconds=5.0, retention_ttl_seconds=1.0)

    assert policy.live_ttl_seconds == 5.0
    assert policy.retention_ttl_seconds == 5.0


def test_is_live_uses_live_ttl_boundary() -> None:
    policy = SensorLivenessPolicy(live_ttl_seconds=10.0, retention_ttl_seconds=30.0)
    record = _make_record("001122334455", last_seen_mono=100.0)

    assert policy.is_live(record, 110.0) is True
    assert policy.is_live(record, 110.1) is False


def test_is_retained_uses_retention_ttl_boundary() -> None:
    policy = SensorLivenessPolicy(live_ttl_seconds=10.0, retention_ttl_seconds=30.0)
    record = _make_record("001122334455", last_seen_mono=100.0)

    assert policy.is_retained(record, 130.0) is True
    assert policy.is_retained(record, 130.1) is False


def test_active_sensor_ids_returns_live_records_in_mapping_order() -> None:
    policy = SensorLivenessPolicy(live_ttl_seconds=10.0, retention_ttl_seconds=30.0)
    sensors = {
        "001122334455": _make_record("001122334455", last_seen_mono=100.0),
        "aabbccddeeff": _make_record("aabbccddeeff", last_seen_mono=90.0),
        "112233445566": _make_record("112233445566", last_seen_mono=104.0),
    }

    assert policy.active_sensor_ids(sensors, 105.0) == ["001122334455", "112233445566"]


def test_stale_sensor_ids_ignores_never_seen_records_and_preserves_order() -> None:
    policy = SensorLivenessPolicy(live_ttl_seconds=10.0, retention_ttl_seconds=30.0)
    sensors = {
        "001122334455": _make_record("001122334455", last_seen_mono=60.0),
        "aabbccddeeff": _make_record("aabbccddeeff", last_seen_mono=0.0),
        "112233445566": _make_record("112233445566", last_seen_mono=90.0),
    }

    assert policy.stale_sensor_ids(sensors, 100.0) == ["001122334455"]
