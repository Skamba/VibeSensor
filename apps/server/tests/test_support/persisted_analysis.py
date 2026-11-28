from __future__ import annotations

from copy import deepcopy
from typing import cast

from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.persisted_analysis import PersistedAnalysis


def make_persisted_analysis(payload: dict[str, object] | PersistedAnalysis) -> PersistedAnalysis:
    if isinstance(payload, PersistedAnalysis):
        return payload
    return PersistedAnalysis(payload=deepcopy(cast(AnalysisSummary, dict(payload))))
