"""Tests for issue #284: speed reads and status snapshots must not mutate state.

Verifies that:
- resolve_speed() is pure (no side effects)
- status_snapshot() does not mutate connection_state
- Multiple reads per tick yield consistent results
"""

from __future__ import annotations

import copy

import pytest
from test_support.gps import set_gps_snapshot_age

from vibesensor.speed.gps_speed import GPSSpeedMonitor


def _snapshot(m: GPSSpeedMonitor) -> dict:
    """Capture all mutable public attributes."""
    return {k: copy.deepcopy(v) for k, v in m.__dict__.items()}


# ---------------------------------------------------------------------------
# resolve_speed() is pure
# ---------------------------------------------------------------------------


def _make_fresh_gps() -> GPSSpeedMonitor:
    m = GPSSpeedMonitor(gps_enabled=True)
    m.speed_mps = 10.0
    set_gps_snapshot_age(m)
    return m


def _make_stale_gps() -> GPSSpeedMonitor:
    m = GPSSpeedMonitor(gps_enabled=True)
    m.speed_mps = 10.0
    set_gps_snapshot_age(m, age_s=999)
    return m


def _make_manual_override() -> GPSSpeedMonitor:
    m = GPSSpeedMonitor(gps_enabled=True)
    m.manual_source_selected = True
    m.override_speed_mps = 25.0
    return m


def _make_disconnected() -> GPSSpeedMonitor:
    m = GPSSpeedMonitor(gps_enabled=True)
    m.connection_state = "disconnected"
    return m


def _make_override_plus_gps() -> GPSSpeedMonitor:
    m = GPSSpeedMonitor(gps_enabled=True)
    m.manual_source_selected = True
    m.override_speed_mps = 25.0
    m.speed_mps = 10.0
    set_gps_snapshot_age(m)
    return m


def _make_stale_gps_with_fallback() -> GPSSpeedMonitor:
    m = _make_stale_gps()
    m.manual_source_selected = False  # GPS primary, override is fallback only
    m.override_speed_mps = 25.0
    return m


_ALL_MONITOR_STATES = [
    pytest.param(_make_fresh_gps, id="fresh_gps"),
    pytest.param(_make_stale_gps, id="stale_gps"),
    pytest.param(_make_stale_gps_with_fallback, id="stale_gps_with_fallback"),
    pytest.param(_make_manual_override, id="manual_override"),
    pytest.param(_make_disconnected, id="disconnected"),
    pytest.param(_make_override_plus_gps, id="override_plus_gps"),
]


@pytest.mark.parametrize("factory", _ALL_MONITOR_STATES)
def test_speed_reads_are_pure_and_repeatable(factory) -> None:
    """resolve_speed() never mutates and always agrees."""
    m = factory()
    before = _snapshot(m)

    results = [m.resolve_speed() for _ in range(5)]

    assert _snapshot(m) == before
    assert all(r == results[0] for r in results)


class TestStatusSnapshotNoMutation:
    @pytest.mark.parametrize(
        ("age_s", "reported_state"),
        [pytest.param(None, "connected", id="fresh"), pytest.param(999, "stale", id="stale")],
    )
    def test_status_snapshot_does_not_mutate_connection_state(
        self, age_s: float | None, reported_state: str
    ) -> None:
        """GPS status reporting used to flip connection_state to 'stale' as a side effect."""
        m = GPSSpeedMonitor(gps_enabled=True)
        m.connection_state = "connected"
        m.speed_mps = 10.0
        if age_s is None:
            set_gps_snapshot_age(m)
        else:
            set_gps_snapshot_age(m, age_s=age_s)

        assert m.status_snapshot().connection_state == reported_state
        assert m.connection_state == "connected"
