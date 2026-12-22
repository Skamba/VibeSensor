"""The speed and engine RPM recorded with a live sample."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from vibesensor.common.units import MPS_TO_KMH
from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.order_reference import order_reference_spec_from_snapshot

if TYPE_CHECKING:
    from vibesensor.speed.speed_resolution import AlignedSpeedContext

__all__ = ["SpeedContext", "resolve_speed_context"]


class SpeedContext(NamedTuple):
    """The speed-related values of one sample, named as they are stored."""

    speed_kmh: float | None
    gps_speed_kmh: float | None
    speed_source: str
    engine_rpm: float | None
    engine_rpm_source: str


def resolve_speed_context(
    aligned: AlignedSpeedContext, analysis_settings: AnalysisSettingsSnapshot
) -> SpeedContext:
    """Turn the readings of a sample's window into its stored speed values.

    Without a speed near the window the source is stored as ``"<source>_unaligned"``.
    The engine RPM is the measured one, else estimated from the speed and the car's ratios.
    """
    speed_kmh = None if aligned.speed_mps is None else aligned.speed_mps * MPS_TO_KMH
    engine_rpm = aligned.engine_rpm
    engine_rpm_source = "obd2"
    if engine_rpm is None:
        order_reference = order_reference_spec_from_snapshot(analysis_settings)
        if speed_kmh is not None and order_reference is not None:
            engine_rpm = order_reference.engine_rpm_from_speed_kmh(speed_kmh)
        if engine_rpm is not None:
            engine_rpm_source = "estimated_from_speed_and_ratios"
        else:
            engine_rpm_source = "context_unaligned" if speed_kmh is None else "missing"
    return SpeedContext(
        speed_kmh=speed_kmh,
        gps_speed_kmh=(
            None if aligned.gps_speed_mps is None else aligned.gps_speed_mps * MPS_TO_KMH
        ),
        speed_source=aligned.source if speed_kmh is not None else f"{aligned.source}_unaligned",
        engine_rpm=engine_rpm,
        engine_rpm_source=engine_rpm_source,
    )
