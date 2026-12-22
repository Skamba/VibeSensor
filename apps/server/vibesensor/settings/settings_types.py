"""The UI preferences' allowed values."""

from __future__ import annotations

from typing import Literal

__all__ = ["LanguageCode", "SpeedUnitCode"]

type LanguageCode = Literal["en", "nl"]
type SpeedUnitCode = Literal["kmh", "mps"]
