"""Stateless rotational-speed payload builders."""

from __future__ import annotations

from collections.abc import Sequence

from vibesensor.common.type_checks import NUMERIC_TYPES
from vibesensor.common.units import SECONDS_PER_MINUTE
from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.engine_profile import UNKNOWN_ENGINE_ORDERS, EngineOrder
from vibesensor.domain.order_reference import order_reference_spec_from_snapshot
from vibesensor.dsp.order_bands import build_order_bands, vehicle_orders_hz
from vibesensor.live.payload_types import (
    RotationalSpeedMode,
    RotationalSpeedReason,
    RotationalSpeedsPayload,
    RotationalSpeedValuePayload,
)
from vibesensor.speed.speed_source_config import ResolvedSpeedSource


def rotational_basis_speed_source(
    selected_source: str,
    *,
    gps_enabled: bool,
    resolution_source: ResolvedSpeedSource,
) -> str:
    """Determine the basis speed source label for rotational RPM display."""
    if resolution_source == "fallback_manual":
        return "fallback_manual"
    source = str(selected_source or "gps").strip().lower()
    if source in ("manual", "obd2"):
        return source
    return "gps" if gps_enabled else "unknown"


def build_rotational_speeds_payload(
    *,
    basis_speed_source: str,
    speed_mps: float | None,
    measured_engine_rpm: float | None = None,
    analysis_settings: AnalysisSettingsSnapshot,
    engine_orders: Sequence[EngineOrder] = UNKNOWN_ENGINE_ORDERS,
) -> RotationalSpeedsPayload:
    """Assemble the ``rotational_speeds`` sub-dict for the WS payload.

    Each family is independent: a missing reference blanks only its own
    family, and a fresh measured engine RPM (OBD-II) drives the engine values.
    A blank family's ``reason`` names the first missing reference
    (``missing_tire``, ``missing_final_drive``, ``missing_gear_ratio``), else
    ``speed_unavailable``. The engine bands are *engine_orders* (the active
    car's engine profile's).
    """
    measured_rpm = (
        float(measured_engine_rpm)
        if isinstance(measured_engine_rpm, NUMERIC_TYPES)
        and not isinstance(measured_engine_rpm, bool)
        and measured_engine_rpm > 0
        else None
    )
    orders_hz = vehicle_orders_hz(
        speed_mps=speed_mps,
        settings=analysis_settings,
        measured_engine_rpm=measured_rpm,
    )
    spec = order_reference_spec_from_snapshot(analysis_settings)
    wheel_missing: RotationalSpeedReason | None = (
        None if spec is not None and spec.supports_wheel_reference else "missing_tire"
    )
    drive_missing: RotationalSpeedReason | None = wheel_missing or (
        None if spec is not None and spec.supports_driveshaft_reference else "missing_final_drive"
    )
    engine_missing: RotationalSpeedReason | None = drive_missing or (
        None if spec is not None and spec.supports_engine_reference else "missing_gear_ratio"
    )

    def _value(
        hz: float | None,
        *,
        mode: RotationalSpeedMode,
        missing: RotationalSpeedReason | None,
    ) -> RotationalSpeedValuePayload:
        if hz is None:
            return {"rpm": None, "mode": "calculated", "reason": missing or "speed_unavailable"}
        return {"rpm": hz * SECONDS_PER_MINUTE, "mode": mode, "reason": None}

    bands = build_order_bands(orders_hz, engine_orders)
    return {
        "basis_speed_source": basis_speed_source,
        "wheel": _value(orders_hz.get("wheel_hz"), mode="calculated", missing=wheel_missing),
        "driveshaft": _value(orders_hz.get("drive_hz"), mode="calculated", missing=drive_missing),
        "engine": _value(
            orders_hz.get("engine_hz"),
            mode="measured" if measured_rpm is not None else "calculated",
            missing=engine_missing,
        ),
        "order_bands": bands or None,
    }
