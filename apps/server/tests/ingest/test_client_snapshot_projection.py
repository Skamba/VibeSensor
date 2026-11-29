"""Tests for the pure registry-to-ClientSnapshot projection."""

from __future__ import annotations

from vibesensor.ingest.registry import (
    ClientLivenessPolicy,
    ClientRecord,
    project_client_snapshots,
)


def _make_record(
    client_id: str = "aabbccddeeff",
    name: str = "Sensor-1",
    last_seen: float = 1000.0,
    last_seen_mono: float = 500.0,
    **kwargs,
) -> ClientRecord:
    return ClientRecord(
        client_id=client_id,
        name=name,
        last_seen=last_seen,
        last_seen_mono=last_seen_mono,
        **kwargs,
    )


_POLICY = ClientLivenessPolicy(live_ttl_seconds=10.0, retention_ttl_seconds=30.0)


class TestProjectClientSnapshots:
    """Cover connected/offline projection and ages."""

    def test_connected_record_projects_age(self) -> None:
        """Active record within the live TTL → connected, with its age."""
        rec = _make_record(last_seen=1000.0, last_seen_mono=100.0)
        snaps = project_client_snapshots(
            {rec.client_id: rec},
            now_wall=1002.5,
            now_mono=102.5,
            policy=_POLICY,
        )
        assert len(snaps) == 1
        assert snaps[0].client_id == rec.client_id
        assert snaps[0].connected is True
        assert snaps[0].last_seen_age_ms == 2500

    def test_disconnected_record_past_ttl(self) -> None:
        """Record whose mono time exceeds TTL → connected=False."""
        rec = _make_record(last_seen_mono=100.0)
        clients = {rec.client_id: rec}
        snaps = project_client_snapshots(
            clients,
            now_wall=1100.0,
            now_mono=200.0,
            policy=_POLICY,
        )
        assert snaps[0].connected is False
