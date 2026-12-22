"""The current boot, the span over which ``time.monotonic`` is one clock, and its state files."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from pathlib import Path

__all__ = ["BootStateFile", "current_boot_id"]

LOGGER = logging.getLogger(__name__)

_BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")


def current_boot_id() -> str | None:
    """Return the kernel's random id for this boot, or ``None`` off Linux.

    ``CLOCK_MONOTONIC`` is system-wide and restarts at each boot, so two
    monotonic readings compare only when they carry the same boot id.
    """
    try:
        boot_id = _BOOT_ID_PATH.read_text(encoding="ascii").strip()
    except OSError:
        return None
    return boot_id or None


class BootStateFile:
    """A small JSON object that a server restart keeps and a reboot drops.

    Without a path, or without a boot id (off Linux a restart cannot be told
    from a reboot), nothing is saved and :meth:`load` is empty.
    """

    __slots__ = ("_boot_id", "_path", "_save_failed")

    def __init__(
        self, path: Path | None, *, boot_id: Callable[[], str | None] = current_boot_id
    ) -> None:
        self._boot_id = boot_id()
        self._path = path if self._boot_id is not None else None
        self._save_failed = False

    def load(self) -> dict[str, object]:
        """The values this boot saved; empty when it saved none."""
        if self._path is None:
            return {}
        try:
            state = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            LOGGER.warning("Ignoring unreadable state file %s: %s", self._path, exc)
            return {}
        if not isinstance(state, dict) or state.get("boot_id") != self._boot_id:
            return {}
        return state

    def save(self, values: dict[str, object]) -> bool:
        """Replace the file with *values*; ``False`` when it could not (logged once in a row)."""
        if self._path is None:
            return True
        # No fsync: a power cut ends the boot, and with it the use of this state.
        tmp_path = self._path.with_name(f".{self._path.name}.tmp")
        try:
            tmp_path.write_text(json.dumps({"boot_id": self._boot_id, **values}), encoding="utf-8")
            os.replace(tmp_path, self._path)
        except OSError as exc:
            if not self._save_failed:
                LOGGER.warning("Could not save %s: %s", self._path, exc)
            self._save_failed = True
            return False
        self._save_failed = False
        return True
