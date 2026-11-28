"""Behavior tests for GPS fallback settings and manual overrides."""

from __future__ import annotations

import math

import pytest

from vibesensor.speed.gps_speed import GPSSpeedMonitor


def _apply(
    monitor: GPSSpeedMonitor,
    *,
    speed_kmh: float | None = None,
    manual: bool = True,
    stale_timeout_s: float | None = None,
) -> float | None:
    return monitor.apply_speed_source_settings(
        effective_speed_kmh=speed_kmh,
        manual_source_selected=manual,
        stale_timeout_s=stale_timeout_s,
    )


class TestGPSFallbackSettings:
    """Cover fallback timeout clamping and manual-source toggles."""

    def test_stale_timeout_is_clamped(self) -> None:
        monitor = GPSSpeedMonitor(gps_enabled=True)
        _apply(monitor, stale_timeout_s=0.1)
        assert monitor.stale_timeout_s == 3.0

        _apply(monitor, stale_timeout_s=99999)
        assert monitor.stale_timeout_s == 120.0

        _apply(monitor, stale_timeout_s=30)
        assert monitor.stale_timeout_s == 30

    @pytest.mark.parametrize("value", [float("nan"), float("inf")])
    def test_override_non_finite_clears(self, value: float) -> None:
        monitor = GPSSpeedMonitor(gps_enabled=False)
        _apply(monitor, speed_kmh=80.0)
        assert monitor.override_speed_mps is not None
        _apply(monitor, speed_kmh=value)
        assert monitor.override_speed_mps is None

    def test_manual_source_selection(self) -> None:
        monitor = GPSSpeedMonitor(gps_enabled=True)
        assert monitor.manual_source_selected is True
        _apply(monitor, manual=False)
        assert monitor.manual_source_selected is False


def test_speed_override_rejects_negative_and_non_finite_values() -> None:
    monitor = GPSSpeedMonitor(gps_enabled=False)
    for invalid_kmh in (-1.0, math.inf, math.nan):
        assert _apply(monitor, speed_kmh=invalid_kmh) is None
    assert monitor.override_speed_mps is None


def test_manual_speed_override_is_capped_at_500_kmh() -> None:
    monitor = GPSSpeedMonitor(gps_enabled=False)

    assert _apply(monitor, speed_kmh=600.0) == 500.0
    assert monitor.override_speed_mps == pytest.approx(500.0 / 3.6)
