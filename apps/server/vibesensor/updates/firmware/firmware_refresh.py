"""ESP firmware cache refresh collaborator for updater runs."""

from __future__ import annotations

import sys
from pathlib import Path

from vibesensor.common.exceptions import UpdateReleaseError
from vibesensor.common.process_settings import load_update_env_settings
from vibesensor.updates.runner import UpdateCommandExecutor
from vibesensor.updates.status.tracker import UpdateStatusTracker

__all__ = ["FirmwareRefresher"]

# Calls the ``vibesensor-fw-refresh`` entry point in the running interpreter
# rather than ``python -m`` on its module: a module run without a main block
# imports, does nothing and exits 0 (an earlier refresh did exactly that, so
# every update reported a refreshed cache that was never fetched).
_REFRESH_CLI = (
    "from vibesensor.updates.firmware.firmware_cache import refresh_cache_cli; refresh_cache_cli()"
)


class FirmwareRefresher:
    """Run the firmware-cache refresh command."""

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

    async def refresh_esp_firmware(self, pinned_tag: str = "") -> None:
        """Refresh the firmware cache; ``UpdateReleaseError`` when that fails."""

        self._status.log("Refreshing ESP firmware cache...")
        result = await self._commands.run(
            # The cache the ESP flasher reads, not a fixed path.
            self.command(load_update_env_settings().firmware_cache_dir, pinned_tag=pinned_tag),
            phase="downloading",
            timeout=self._timeout_s,
        )
        if result.returncode != 0:
            raise UpdateReleaseError(
                f"ESP firmware cache refresh failed (exit {result.returncode})",
                phase="downloading",
                detail=result.stderr,
            )
        self._status.log("ESP firmware cache refresh completed successfully")
