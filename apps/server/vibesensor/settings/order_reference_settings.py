"""The order-reference spec of an analysis-settings snapshot."""

from __future__ import annotations

from functools import lru_cache

from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.order_reference import (
    ORDER_REFERENCE_KEYS,
    OrderReferenceSpec,
    order_reference_spec_from_mapping,
)

__all__ = ["order_reference_spec_from_snapshot"]


@lru_cache(maxsize=8)
def order_reference_spec_from_snapshot(
    snapshot: AnalysisSettingsSnapshot,
) -> OrderReferenceSpec | None:
    """Build an order-reference spec from a typed analysis-settings snapshot.

    Cached: both are frozen, and the live tick and the post-stop analysis ask
    for the same car's spec for every sample.
    """

    return order_reference_spec_from_mapping(
        {key: getattr(snapshot, key) for key in ORDER_REFERENCE_KEYS},
    )
