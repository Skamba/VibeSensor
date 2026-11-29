"""Shared vehicle-order math for live telemetry and diagnostics."""

from __future__ import annotations

from collections.abc import Sequence
from math import isfinite
from typing import Final, NotRequired, TypedDict

import numpy as np
import numpy.typing as npt

from vibesensor.common.units import SECONDS_PER_MINUTE
from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.engine_profile import UNKNOWN_ENGINE_ORDERS, EngineOrder
from vibesensor.domain.finding import workshop_order_code
from vibesensor.domain.order_reference import OrderFrequencies
from vibesensor.settings.order_reference_settings import order_reference_spec_from_snapshot

HARMONIC_2X: Final[float] = 2.0
"""Multiplier for the second harmonic of a fundamental frequency."""

MIN_OVERLAP_TOLERANCE: Final[float] = 0.025
"""Minimum relative tolerance used when checking whether two rotational
orders (e.g. driveshaft 1× and engine 1×) overlap in frequency."""

FREQUENCY_EPSILON_HZ: Final[float] = 1e-6
"""Tiny guard value to prevent division-by-zero in frequency ratios."""

ORDER_TOLERANCE_REL: Final[float] = 0.08
"""Relative frequency tolerance for matching observed peaks to predicted
rotational-order frequencies."""

ORDER_TOLERANCE_MIN_HZ: Final[float] = 0.5
"""Minimum absolute frequency tolerance (Hz) for order matching, preventing
overly tight matches at low frequencies."""

WHEEL_ORDER_PATH_COMPLIANCE: Final[float] = 1.5
"""Path compliance for wheel orders: tire, hub and suspension bushings broaden
the peak, so wheel-order tolerance is widened by ``sqrt(1.5)``."""

RIGID_ORDER_PATH_COMPLIANCE: Final[float] = 1.0
"""Path compliance for stiffly coupled driveshaft and engine orders."""

__all__ = [
    "build_order_bands",
    "order_peak_tolerance_hz",
    "order_peak_tolerances_hz",
    "vehicle_orders_hz",
]


class OrderBandPayload(TypedDict):
    key: str
    code: str
    """The report's workshop label: T1, T2, P1, E1, E2, E3, E1.5; ``P1/E1`` where
    the propshaft and the engine turn together."""
    center_hz: float
    tolerance: float
    # The engine's firing order (E3 for a six); absent on every other band.
    firing: NotRequired[bool]
    heard_at: NotRequired[list[str]]
    """The sensor ids whose last few seconds of spectra hear the order at its
    line, strongest first, by the report's significance rule; absent where
    none does (``live/order_hearing.py``)."""


def order_peak_tolerance_hz(*, predicted_hz: float, path_compliance: float) -> float:
    """Return the match tolerance (Hz) for one predicted order frequency.

    Post-run diagnostics match peaks with this window, and live order bands
    are drawn with it too, so what the live spectrum shows as "inside the band"
    is what the report counts as an order match.
    """

    compliance_scale = path_compliance**0.5
    return float(
        max(
            ORDER_TOLERANCE_MIN_HZ,
            predicted_hz * ORDER_TOLERANCE_REL * compliance_scale,
        )
    )


def order_peak_tolerances_hz(
    predicted_hz: npt.NDArray[np.float64], *, path_compliance: float
) -> npt.NDArray[np.float64]:
    """``order_peak_tolerance_hz`` of each predicted frequency, the same to the bit."""
    compliance_scale = path_compliance**0.5
    tolerance_hz: npt.NDArray[np.float64] = np.maximum(
        ORDER_TOLERANCE_MIN_HZ, predicted_hz * ORDER_TOLERANCE_REL * compliance_scale
    )
    return tolerance_hz


def _relative_tolerance(center_hz: float, path_compliance: float) -> float:
    if center_hz <= 0:
        return 0.0
    return (
        order_peak_tolerance_hz(predicted_hz=center_hz, path_compliance=path_compliance) / center_hz
    )


def _band(key: str, center_hz: float, tolerance: float) -> OrderBandPayload:
    code = workshop_order_code(key)
    assert code is not None, key
    return {"key": key, "code": code, "center_hz": center_hz, "tolerance": tolerance}


def build_order_bands(
    orders_hz: OrderFrequencies, engine_orders: Sequence[EngineOrder] = UNKNOWN_ENGINE_ORDERS
) -> list[OrderBandPayload]:
    """Pre-compute order tolerance bands so the frontend doesn't duplicate this math.

    Only the order families present in *orders_hz* get bands. The engine's are
    *engine_orders* (the car's engine profile's, E1 and E2 when it is not
    known), its firing order marked. Each band carries the report's workshop
    label (``code``), so the live spectrum names an order as the report does.
    """
    bands: list[OrderBandPayload] = []
    wheel_hz = orders_hz.get("wheel_hz")
    drive_hz = orders_hz.get("drive_hz")
    engine_hz = orders_hz.get("engine_hz")
    if wheel_hz is not None:
        wheel_2x_hz = wheel_hz * HARMONIC_2X
        bands.append(
            _band("wheel_1x", wheel_hz, _relative_tolerance(wheel_hz, WHEEL_ORDER_PATH_COMPLIANCE))
        )
        bands.append(
            _band(
                "wheel_2x",
                wheel_2x_hz,
                _relative_tolerance(wheel_2x_hz, WHEEL_ORDER_PATH_COMPLIANCE),
            )
        )
    drive_tol = (
        _relative_tolerance(drive_hz, RIGID_ORDER_PATH_COMPLIANCE) if drive_hz is not None else 0.0
    )
    engine_tol = (
        _relative_tolerance(engine_hz, RIGID_ORDER_PATH_COMPLIANCE)
        if engine_hz is not None
        else 0.0
    )
    if drive_hz is not None and engine_hz is not None:
        overlap_tol = max(
            MIN_OVERLAP_TOLERANCE,
            orders_hz.get("drive_uncertainty_pct", 0.0)
            + orders_hz.get("engine_uncertainty_pct", 0.0),
        )
        if abs(drive_hz - engine_hz) / max(FREQUENCY_EPSILON_HZ, engine_hz) < overlap_tol:
            bands.append(
                {
                    "key": "driveshaft_engine_1x",
                    "code": "P1/E1",
                    "center_hz": drive_hz,
                    "tolerance": max(drive_tol, engine_tol),
                },
            )
        else:
            bands.append(_band("driveshaft_1x", drive_hz, drive_tol))
            bands.append(_band("engine_1x", engine_hz, engine_tol))
    elif drive_hz is not None:
        bands.append(_band("driveshaft_1x", drive_hz, drive_tol))
    elif engine_hz is not None:
        bands.append(_band("engine_1x", engine_hz, engine_tol))
    if engine_hz is not None:
        for order in engine_orders:
            # E1 is drawn above, merged with the driveshaft's when they coincide.
            if order.multiple == 1.0:
                continue
            center_hz = engine_hz * order.multiple
            band = _band(
                order.key, center_hz, _relative_tolerance(center_hz, RIGID_ORDER_PATH_COMPLIANCE)
            )
            if "firing" in order.roles:
                band["firing"] = True
            bands.append(band)
    return bands


def vehicle_orders_hz(
    *,
    speed_mps: float | None,
    settings: AnalysisSettingsSnapshot,
    measured_engine_rpm: float | None = None,
) -> OrderFrequencies:
    """Return the order frequencies (Hz) the car's references and live data support.

    Wheel and driveshaft orders follow speed and the tire/final drive. Engine
    orders come from a fresh measured RPM (OBD-II) when given, otherwise from
    speed and the ratios (which assumes top gear).
    """
    orders: OrderFrequencies = {}
    if speed_mps is not None and isfinite(speed_mps) and speed_mps > 0:
        order_reference_spec = order_reference_spec_from_snapshot(settings)
        if order_reference_spec is not None:
            orders = order_reference_spec.orders_hz_from_speed_mps(speed_mps)
    if (
        measured_engine_rpm is not None
        and isfinite(measured_engine_rpm)
        and measured_engine_rpm > 0
    ):
        orders["engine_hz"] = measured_engine_rpm / SECONDS_PER_MINUTE
        orders["engine_uncertainty_pct"] = 0.0
    return orders
