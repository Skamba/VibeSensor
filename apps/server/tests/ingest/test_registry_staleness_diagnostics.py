"""Registry staleness and diagnostics contracts."""

from __future__ import annotations

from test_support.runtime_lifecycle import build_registry as _build_registry
from test_support.runtime_lifecycle import make_hello_message as _make_hello_message

from vibesensor.ingest.protocol_messages import HelloMessage
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.ingest.sensor_payloads import snapshot_for_api


def test_registry_evicts_stale_sensors() -> None:
    registry = _build_registry(live_ttl_seconds=2.0, retention_ttl_seconds=1.0)

    fresh = _make_hello_message("001122334455", control_port=9010, name="fresh")
    stale = _make_hello_message(control_port=9011, name="stale")
    registry.update_from_hello(stale, ("10.4.0.2", 9000), now_mono=1.0)
    registry.update_from_hello(fresh, ("10.4.0.3", 9001), now_mono=3.0)

    assert set(registry.active_sensor_ids(now_mono=3.1)) == {"001122334455"}
    # A retention shorter than the live time counts as the live time.
    assert registry.evict_stale(now_mono=2.9) == []
    evicted = registry.evict_stale(now_mono=3.1)
    assert evicted == ["aabbccddeeff"]
    assert registry.get("aabbccddeeff") is None


def test_registry_staleness_uses_monotonic_clock_when_now_not_provided(
    monkeypatch,
) -> None:
    registry = _build_registry(live_ttl_seconds=10.0, retention_ttl_seconds=30.0)
    now = {"wall": 1_000.0, "mono": 100.0}

    monkeypatch.setattr("vibesensor.ingest.registry.time.time", lambda: now["wall"])
    monkeypatch.setattr("vibesensor.ingest.registry.time.monotonic", lambda: now["mono"])

    hello = _make_hello_message("001122334455", name="sensor")
    registry.update_from_hello(hello, ("10.4.0.2", 9010))

    now["wall"] = 50_000.0
    now["mono"] = 105.0

    assert registry.active_sensor_ids() == ["001122334455"]
    row = snapshot_for_api(
        registry,
    )[0]
    assert row["connected"] is True

    now["mono"] = 120.1
    assert registry.active_sensor_ids() == []
    stale_row = snapshot_for_api(registry)[0]
    assert stale_row["connected"] is False
    # The age counts on the monotonic clock: the wall clock stepped 49,000 s
    # forward meanwhile (an NTP or browser clock set on a Pi without an RTC).
    assert stale_row["last_seen_age_ms"] == 20_100


def test_registry_retains_stale_sensor_until_retention_ttl() -> None:
    registry = SensorRegistry(
        live_ttl_seconds=5.0,
        retention_ttl_seconds=30.0,
    )
    hello = HelloMessage(
        sensor_id=bytes.fromhex("001122334455"),
        control_port=9010,
        sample_rate_hz=800,
        name="sensor",
        firmware_version="fw",
    )
    registry.update_from_hello(hello, ("10.4.0.2", 9010), now_mono=1.0)

    assert registry.active_sensor_ids(now_mono=6.0) == ["001122334455"]
    stale_row = snapshot_for_api(registry, now_mono=9.0)[0]
    assert stale_row["connected"] is False
    assert stale_row["last_seen_age_ms"] == 8000
    assert registry.active_sensor_ids(now_mono=6.1) == []
    assert registry.evict_stale(now_mono=31.0) == []

    assert registry.evict_stale(now_mono=31.1) == ["001122334455"]
    assert registry.get("001122334455") is None
