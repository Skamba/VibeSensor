"""Diagnostics-internal type aliases."""

from __future__ import annotations

from collections.abc import Sequence

from vibesensor.domain.driving_segment import DrivingPhase

type PhaseLabel = DrivingPhase | str
type PhaseLabels = Sequence[PhaseLabel]
