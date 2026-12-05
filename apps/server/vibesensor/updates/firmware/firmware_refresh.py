"""ESP firmware cache refresh collaborator for updater runs."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from vibesensor.common.process_settings import load_update_env_settings
from vibesensor.updates.models import UpdatePhase
from vibesensor.updates.runner import UpdateCommandExecutor
from vibesensor.updates.status.tracker import UpdateStatusTracker

__all__ = ["FirmwareRefreshResult", "FirmwareRefresher"]

# Calls the ``vibesensor-fw-refresh`` entry point in the running interpreter
# rather than ``python -m`` on its module: a module run without a main block
# imports, does nothing and exits 0 (an earlier refresh did exactly that, so
# every update reported a refreshed cache that was never fetched).
_REFRESH_CLI = (
    "from vibesensor.updates.firmware.firmware_cache import refresh_cache_cli; refresh_cache_cli()"
)


@dataclass(frozen=True, slots=True)
class FirmwareRefreshResult:
    """Explicit firmware-cache refresh outcome returned to workflow callers."""

    succeeded: bool
    phase: UpdatePhase = UpdatePhase.downloading
    message: str = ""
    detail: str = ""

    @classmethod
    def success(cls) -> FirmwareRefreshResult:
        return cls(succeeded=True)

    @classmethod
    def failure(
        cls,
        *,
        message: str,
        detail: str = "",
        phase: UpdatePhase = UpdatePhase.downloading,
    ) -> FirmwareRefreshResult:
        return cls(
            succeeded=False,
            phase=phase,
            message=message,
            detail=detail,
        )


class FirmwareRefresher:
    """Run one firmware-cache refresh command and return an explicit outcome."""

    __slots__ = ("_commands", "_status", "_timeout_s")

    def __init__(
        self,
        *,
        commands: UpdateCommandExecutor,
        status: UpdateStatusTracker,
        timeout_s: float,
    ) -> None:
        self._commands = commands
        self._status = status
        self._timeout_s = timeout_s

    @staticmethod
    def command(cache_dir: Path, *, pinned_tag: str) -> list[str]:
        """The refresh command line: the cache CLI for *cache_dir*, pinned to *pinned_tag*."""
        command = [sys.executable, "-c", _REFRESH_CLI, "--cache-dir", str(cache_dir)]
        if pinned_tag:
            command.extend(["--tag", pinned_tag])
        return command

    async def refresh_esp_firmware(self, pinned_tag: str = "") -> FirmwareRefreshResult:
        """Refresh the firmware cache and return the explicit outcome."""

        self._status.log("Refreshing ESP firmware cache...")
        result = await self._commands.run(
            # The cache the ESP flasher reads, not a fixed path.
            self.command(load_update_env_settings().firmware_cache_dir, pinned_tag=pinned_tag),
            phase="downloading",
            timeout=self._timeout_s,
        )
        if result.returncode != 0:
            return FirmwareRefreshResult.failure(
                message=f"ESP firmware cache refresh failed (exit {result.returncode})",
                detail=result.stderr,
            )
        self._status.log("ESP firmware cache refresh completed successfully")
        return FirmwareRefreshResult.success()
