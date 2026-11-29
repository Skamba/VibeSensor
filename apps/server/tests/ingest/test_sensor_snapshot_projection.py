"""Tests for the pure registry-to-SensorSnapshot projection."""

from __future__ import annotations

from unittest.mock import MagicMock

from vibesensor.ingest.registry import (
    SensorLivenessPolicy,
    SensorRecord,
    project_sensor_snapshots,
)


def _make_record(
    sensor_id: str = "aabbccddeeff",
    name: str = "Sensor-1",
    last_seen: float = 1000.0,
    last_seen_mono: float = 500.0,
    **kwargs,
) -> SensorRecord:
    return SensorRecord(
        sensor_id=sensor_id,
        name=name,
        last_seen=last_seen,
        last_seen_mono=last_seen_mono,
        **kwargs,
    )


def _make_metadata(known_ids: list[str], names: dict[str, str] | None = None) -> MagicMock:
    names = names or {}
    meta = MagicMock()
    meta.known_sensor_ids.return_value = known_ids
    meta.default_name_for.side_effect = lambda cid: names.get(cid, f"Sensor-{cid[:4]}")
    return meta


_POLICY = SensorLivenessPolicy(live_ttl_seconds=10.0, retention_ttl_seconds=30.0)


class TestProjectSensorSnapshots:
    """Cover connected/offline projection and ages."""

    def test_connected_record_projects_age(self) -> None:
        """Active record within the live TTL → connected, with its age."""
        rec = _make_record(last_seen=1000.0, last_seen_mono=100.0)
        snaps = project_sensor_snapshots(
            {rec.sensor_id: rec},
            _make_metadata([rec.sensor_id]),
            now_wall=1002.5,
            now_mono=102.5,
            policy=_POLICY,
        )
        assert len(snaps) == 1
        assert snaps[0].sensor_id == rec.sensor_id
        assert snaps[0].connected is True
        assert snaps[0].last_seen_age_ms == 2500

    def test_disconnected_record_past_ttl(self) -> None:
        """Record whose mono time exceeds TTL → connected=False."""
        rec = _make_record(last_seen_mono=100.0)
        sensors = {rec.sensor_id: rec}
        meta = _make_metadata([rec.sensor_id])
        snaps = project_sensor_snapshots(
            sensors,
            meta,
            now_wall=1100.0,
            now_mono=200.0,
            policy=_POLICY,
        )
        assert snaps[0].connected is False

    def test_missing_record_produces_disconnected_snapshot(self) -> None:
        """Sensor ID known from metadata but no record → disconnected default."""
        cid = "aabbccddeeff"
        meta = _make_metadata([cid], {cid: "My Sensor"})
        snaps = project_sensor_snapshots(
            {},
            meta,
            now_wall=1000.0,
            now_mono=500.0,
            policy=_POLICY,
        )
        assert len(snaps) == 1
        assert snaps[0].connected is False
        assert snaps[0].name == "My Sensor"
