"""The hypotheses the order analysis tests, and the rotation each is a multiple of.

The wheel and driveshaft orders, and the engine orders the car's engine profile
excites.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

import numpy as np
import numpy.typing as npt

from vibesensor.analysis._reference_resolution import (
    driveshaft_hz,
    effective_engine_rpm,
    own_axle_wheel_hz,
)
from vibesensor.analysis.drive_table import DriveTable
from vibesensor.common.units import SECONDS_PER_MINUTE
from vibesensor.domain.engine_profile import EngineProfile, engine_orders
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.dsp.order_bands import (
    RIGID_ORDER_PATH_COMPLIANCE,
    WHEEL_ORDER_PATH_COMPLIANCE,
)
from vibesensor.recording.run_schema import RunMetadata


@dataclass(frozen=True, slots=True)
class ReferenceColumns:
    """Each sample's frequency of one rotation (``reference_columns``)."""

    # NaN where there is none.
    hz: npt.NDArray[np.float64]
    # Whether it is the engine's, at an RPM estimated from the speed.
    rpm_estimated: npt.NDArray[np.bool_]


def reference_columns(
    order_label_base: str, table: DriveTable, context: RunMetadata
) -> ReferenceColumns:
    """Each sample's frequency of the rotation an order of *order_label_base* is a multiple of.

    The same for every order of one rotation (a wheel's T1 to T6), so it is
    worked out once per drive for all of them.
    """
    if order_label_base == "engine":
        engine = effective_engine_rpm(table, context)
        return ReferenceColumns(engine.rpm / SECONDS_PER_MINUTE, engine.estimated)
    hz = (own_axle_wheel_hz if order_label_base == "wheel" else driveshaft_hz)(table, context)
    return ReferenceColumns(hz, np.zeros(table.size, dtype=np.bool_))


def order_label(order: float, base: str) -> str:
    """Return a language-neutral order label like ``'1x wheel'`` or ``'1.5x engine'``."""
    return f"{order:g}x {base}"


# ═══════════════════════════════════════════════════════════════════════════
# Hypothesis catalog
# ═══════════════════════════════════════════════════════════════════════════


@dataclass(slots=True, frozen=True)
class OrderHypothesis:
    key: str
    suspected_source: VibrationSource
    order_label_base: str
    order: float
    # Path compliance factor: models how much the mechanical transmission
    # path between the vibration source and the sensor dampens/broadens
    # the frequency peak.  1.0 = stiff direct coupling (driveshaft), higher
    # values = softer compliant path (wheel through suspension bushings).
    # Used to widen match tolerance and soften error/correlation penalties.
    path_compliance: float = 1.0


# The road-speed orders, the same for every car. Wheel orders travel through
# tire sidewall -> hub -> knuckle -> control arms -> bushings -> subframe ->
# body -> sensor; each rubber component broadens the peak and reduces tracking
# precision. The driveshaft has a shorter, stiffer path: shaft -> diff ->
# subframe -> body.
_ROAD_HYPOTHESES: tuple[OrderHypothesis, ...] = (
    OrderHypothesis(
        "wheel_1x",
        VibrationSource.WHEEL_TIRE,
        "wheel",
        1,
        path_compliance=WHEEL_ORDER_PATH_COMPLIANCE,
    ),
    OrderHypothesis(
        "wheel_2x",
        VibrationSource.WHEEL_TIRE,
        "wheel",
        2,
        path_compliance=WHEEL_ORDER_PATH_COMPLIANCE,
    ),
    OrderHypothesis(
        "driveshaft_1x",
        VibrationSource.DRIVELINE,
        "driveshaft",
        1,
        path_compliance=RIGID_ORDER_PATH_COMPLIANCE,
    ),
    OrderHypothesis(
        "driveshaft_2x",
        VibrationSource.DRIVELINE,
        "driveshaft",
        2,
        path_compliance=RIGID_ORDER_PATH_COMPLIANCE,
    ),
)


# A tyre's non-uniformity or parking flat spot shakes at the wheel's higher
# orders along with its first (a short flat is a pulse per turn, rich in
# harmonics). They are matched only to tell an engine or driveline order that
# lands on one of them from a fault of its own, never diagnosed.
WHEEL_HARMONIC_HYPOTHESES: tuple[OrderHypothesis, ...] = tuple(
    OrderHypothesis(
        f"wheel_{order}x",
        VibrationSource.WHEEL_TIRE,
        "wheel",
        order,
        path_compliance=WHEEL_ORDER_PATH_COMPLIANCE,
    )
    for order in (3, 4, 5, 6)
)


@cache
def order_hypotheses(engine_profile: EngineProfile | None = None) -> tuple[OrderHypothesis, ...]:
    """The hypotheses an order analysis tests: the road-speed orders and the engine's.

    The engine orders are the ones *engine_profile* excites (``engine_orders``);
    without a profile E1 and E2. The engine is stiffly mounted on most vehicles.
    """
    return _ROAD_HYPOTHESES + tuple(
        OrderHypothesis(
            order.key,
            VibrationSource.ENGINE,
            "engine",
            order.multiple,
            path_compliance=RIGID_ORDER_PATH_COMPLIANCE,
        )
        for order in engine_orders(engine_profile)
    )
