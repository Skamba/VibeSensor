"""What a finished external command left behind."""

from __future__ import annotations

from typing import NamedTuple

__all__ = ["CommandResult"]


class CommandResult(NamedTuple):
    """Exit code and captured output of one command, run directly or by the root helper."""

    returncode: int
    stdout: str
    stderr: str

    @property
    def failure_reason(self) -> str:
        """What a failed command printed, or its exit code when it printed nothing."""
        return (self.stderr or self.stdout).strip() or f"exit {self.returncode}"
