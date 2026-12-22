"""Run-context snapshot carrying analysis settings and optional car context."""

from __future__ import annotations

from dataclasses import dataclass, field

from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.car import CarSnapshot

__all__ = ["RunContextSnapshot"]


@dataclass(frozen=True, slots=True)
class RunContextSnapshot:
    """Run-attached interpretive snapshot containing analysis settings
    and optional car context.
    """

    analysis_settings: AnalysisSettingsSnapshot = field(default_factory=AnalysisSettingsSnapshot)
    car: CarSnapshot | None = None
