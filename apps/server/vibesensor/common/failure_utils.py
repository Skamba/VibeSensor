"""Shared failure-message normalization helpers."""

from __future__ import annotations

from typing import Final

__all__ = ["bounded_failure_message"]

_MAX_LENGTH: Final[int] = 240


def bounded_failure_message(exc: BaseException) -> str:
    """What *exc* says (its class name when it says nothing), cut off to fit a status line."""
    message = str(exc).strip() or exc.__class__.__name__
    return message if len(message) <= _MAX_LENGTH else f"{message[: _MAX_LENGTH - 3]}..."
