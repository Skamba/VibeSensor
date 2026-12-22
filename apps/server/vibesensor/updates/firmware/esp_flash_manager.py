"""ESP32 firmware flash orchestration."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from vibesensor.common.exceptions import UpdateError
from vibesensor.updates.firmware.esp_flash_runner import SubprocessFlashCommandRunner
from vibesensor.updates.firmware.esp_flash_types import (
    SENSOR_FIRMWARE_ENV,
    EspFlashHistoryEntry,
    EspFlashState,
    EspFlashStatus,
    FlashCommandRunner,
    FlashLogResponse,
    SerialPortInfo,
    SerialPortProvider,
)
from vibesensor.updates.firmware.esp_serial import (
    PyserialPortProvider,
    resolve_selected_port,
)
from vibesensor.updates.firmware.firmware_bundle import (
    ManifestEnvironment,
    read_meta,
    select_environment,
    validate_bundle,
)
from vibesensor.updates.firmware.firmware_cache import FirmwareCache
from vibesensor.updates.firmware.sensor_wifi_nvs import build_wifi_nvs_image, nvs_partition_span

LOGGER = logging.getLogger(__name__)

_FLASH_HISTORY_LIMIT = 10
_FLASH_LOG_MAX_LINES: int = 2000
_FLASH_LOG_TRIM_TO: int = 1000


class _FlashFailedError(Exception):
    """A flash job ended without flashing: its error message and exit code."""

    def __init__(self, error: str, *, exit_code: int = 1, log_line: str = "") -> None:
        super().__init__(error)
        self.exit_code = exit_code
        self.log_line = log_line


class _FlashCancelledError(Exception):
    """The user cancelled the flash job."""


def _esptool_base_cmd() -> list[str]:
    """The esptool command, or else its module in this interpreter."""
    for name in ("esptool.py", "esptool"):
        esptool = shutil.which(name)
        if esptool:
            return [esptool]
    if importlib.util.find_spec("esptool") is not None:
        return [sys.executable, "-m", "esptool"]
    raise _FlashFailedError(
        "esptool is not installed",
        exit_code=127,
        log_line="esptool not found. Install esptool to flash firmware.",
    )


class EspFlashManager:
    """Manages ESP32 firmware flash jobs: detect ports, run esptool, track history."""

    def __init__(
        self,
        *,
        wifi_ssid: str,
        wifi_psk: str,
        runner: FlashCommandRunner | None = None,
        port_provider: SerialPortProvider | None = None,
        firmware_cache: FirmwareCache,
        update_running: Callable[[], bool] = lambda: False,
    ) -> None:
        self._runner = runner or SubprocessFlashCommandRunner()
        # An update swaps the firmware bundle a flash reads and restarts the
        # server, which cancels a flash mid-write: the two never overlap.
        self._update_running = update_running
        self._ports = port_provider or PyserialPortProvider()
        self._firmware_cache = firmware_cache
        self._wifi_ssid = wifi_ssid
        self._wifi_psk = wifi_psk
        self._status = EspFlashStatus()
        self._task: asyncio.Task[None] | None = None
        self._cancel_event = asyncio.Event()
        self._job_counter = 0
        self._logs: list[str] = []
        # Lines of the job trimmed from the front: indices stay the job's line numbers.
        self._logs_dropped = 0
        self._history: list[EspFlashHistoryEntry] = []

    @property
    def status(self) -> EspFlashStatus:
        return self._status

    @property
    def job_task(self) -> asyncio.Task[None] | None:
        """The background task for the currently running flash job, or None."""
        return self._task

    @property
    def running(self) -> bool:
        """Whether a flash job is in progress."""
        return self._task is not None and not self._task.done()

    def bundled_firmware_version(self) -> str:
        """Version of the sensor firmware this Pi flashes; "" when unknown."""

        return self._firmware_cache.bundled_firmware_version(SENSOR_FIRMWARE_ENV)

    async def list_ports(self) -> list[SerialPortInfo]:
        """List currently detected serial ports."""
        return await self._ports.list_ports()

    def start(self, *, port: str | None, auto_detect: bool) -> int:
        """Start a new flash job and return its monotonically increasing job id."""

        if self.running:
            raise UpdateError("Flash already in progress", status="conflict")
        if self._update_running():
            raise UpdateError(
                "A system update is in progress or restarting the server; "
                "flash once it has finished",
                status="conflict",
            )
        self._job_counter += 1
        self._logs = []
        self._logs_dropped = 0
        self._cancel_event.clear()
        self._status = EspFlashStatus(
            state=EspFlashState.running,
            phase="validating",
            job_id=self._job_counter,
            selected_port=port.strip() if isinstance(port, str) and port.strip() else None,
            auto_detect=auto_detect,
            started_at=time.time(),
            last_success_at=self._status.last_success_at,
        )
        self._task = asyncio.get_running_loop().create_task(self._run_flash_job(), name="esp-flash")
        return self._job_counter

    def cancel(self) -> bool:
        """Request cancellation for the active flash job, if one exists."""

        if self._task is None or self._task.done():
            return False
        self._cancel_event.set()
        return True

    def logs_since(self, after: int) -> FlashLogResponse:
        """The job's log lines from line *after* on; lines already trimmed are skipped
        (``from_index`` says where the page starts)."""

        start = max(after, self._logs_dropped)
        return FlashLogResponse(
            from_index=start,
            next_index=self._logs_dropped + len(self._logs),
            lines=self._logs[start - self._logs_dropped :],
        )

    def history(self) -> list[EspFlashHistoryEntry]:
        """Return completed flash attempts newest-first for the HTTP API."""

        return list(self._history)

    def _append_log(self, line: str) -> None:
        """Append one log line while enforcing the bounded in-memory log buffer."""

        self._logs.append(line)
        if len(self._logs) > _FLASH_LOG_MAX_LINES:
            self._logs_dropped += len(self._logs) - _FLASH_LOG_TRIM_TO
            del self._logs[:-_FLASH_LOG_TRIM_TO]
        self._status.log_count = self._logs_dropped + len(self._logs)
        LOGGER.debug("esp flash [%d]: %s", self._status.log_count, line)

    async def _run_esptool(
        self, phase: str, args: list[str], *, cwd: Path, timeout_s: float, error: str
    ) -> None:
        """Run one esptool phase, streaming its output into the job log."""

        self._status.phase = phase
        self._append_log(f"$ {' '.join(args)}")
        exit_code = await self._runner.run(
            args,
            cwd=str(cwd),
            line_cb=self._append_log,
            cancel_event=self._cancel_event,
            timeout_s=timeout_s,
        )
        if exit_code != 0:
            self._append_log(f"Command exited with code {exit_code}")
        if self._cancel_event.is_set():
            raise _FlashCancelledError
        if exit_code != 0:
            raise _FlashFailedError(error, exit_code=exit_code)

    def _finalize(self, state: EspFlashState, *, exit_code: int, error: str | None = None) -> None:
        """Store terminal job state and append a bounded history entry."""

        status = self._status
        status.state = state
        status.error = error
        status.exit_code = exit_code
        status.finished_at = time.time()
        # `phase` follows the terminal state so API consumers get a coherent picture
        # (e.g. phase="erasing" + state="cancelled" is confusing).
        status.phase = "done" if state == EspFlashState.success else state.value
        if state == EspFlashState.success:
            status.last_success_at = status.finished_at
        self._history.insert(
            0,
            EspFlashHistoryEntry(
                job_id=int(status.job_id or 0),
                state=state,
                selected_port=status.selected_port,
                auto_detect=status.auto_detect,
                started_at=float(status.started_at or time.time()),
                finished_at=status.finished_at,
                exit_code=exit_code,
                error=error,
            ),
        )
        del self._history[_FLASH_HISTORY_LIMIT:]

    async def _run_flash_job(self) -> None:
        """Flash the sensor and record how that ended."""
        try:
            await self._flash()
        except _FlashFailedError as exc:
            if exc.log_line:
                self._append_log(exc.log_line)
            self._finalize(EspFlashState.failed, exit_code=exc.exit_code, error=str(exc))
        except _FlashCancelledError:
            self._finalize(EspFlashState.cancelled, exit_code=130, error="Flash cancelled by user")
        except asyncio.CancelledError:
            self._finalize(
                EspFlashState.cancelled,
                exit_code=130,
                error="Flash cancelled (server shutdown)",
            )
            raise
        except (OSError, ValueError) as exc:
            self._append_log(str(exc))
            self._finalize(EspFlashState.failed, exit_code=1, error=f"Flash failed: {exc}")
        else:
            self._finalize(EspFlashState.success, exit_code=0)

    async def _flash(self) -> None:
        """Erase the sensor, then write the bundle and its Wi-Fi settings.

        Everything that can fail without the board is checked before the erase.
        """
        esptool_cmd = _esptool_base_cmd()
        bundle_dir = self._firmware_cache.active_bundle_dir()
        if bundle_dir is None:
            raise _FlashFailedError(
                "No firmware bundle available (run updater while online)",
                log_line="No valid firmware bundle found in cache. "
                "Run the updater while online (vibesensor-fw-refresh) "
                "or reinstall Pi image with embedded baseline.",
            )

        self._status.phase = "preparing"
        env, images, partition_table = self._read_bundle(bundle_dir)
        try:
            port = resolve_selected_port(self._status.selected_port, await self._ports.list_ports())
        except ValueError as exc:
            raise _FlashFailedError(str(exc), exit_code=2, log_line=str(exc)) from exc
        self._status.selected_port = port

        nvs_offset, nvs_size = nvs_partition_span(partition_table)
        nvs_image = build_wifi_nvs_image(ssid=self._wifi_ssid, psk=self._wifi_psk, size=nvs_size)
        self._append_log(
            f"Sensor will join hotspot '{self._wifi_ssid}' "
            f"({'password-protected' if self._wifi_psk else 'open'})",
        )
        esptool_args = [*esptool_cmd, "--chip", env.chip, "--port", port]
        esptool_args += ["--before", "default_reset", "--after", "hard_reset"]

        await self._run_esptool(
            "erasing",
            [*esptool_args, "erase_flash"],
            cwd=bundle_dir,
            timeout_s=45,
            error="Flash erase step failed",
        )
        with tempfile.TemporaryDirectory(prefix="vibesensor-nvs-") as nvs_dir:
            nvs_path = Path(nvs_dir) / "wifi_nvs.bin"
            nvs_path.write_bytes(nvs_image)
            write_args = ["--baud", "115200", "write_flash", "-z", *images]
            await self._run_esptool(
                "flashing",
                [*esptool_args, *write_args, hex(nvs_offset), str(nvs_path)],
                cwd=bundle_dir,
                timeout_s=120,
                error="Firmware flash failed",
            )

    def _read_bundle(self, bundle_dir: Path) -> tuple[ManifestEnvironment, list[str], bytes]:
        """The sensor's build, esptool's offset and path pair per image, and the
        partition table."""
        meta = read_meta(bundle_dir)
        if meta is None:
            LOGGER.warning("Firmware bundle at %s has no metadata", bundle_dir)
        source, tag = (meta.source, meta.tag) if meta else ("unknown", "unknown")
        self._append_log(f"Using {source} firmware bundle (tag={tag}) from {bundle_dir}")
        env = select_environment(validate_bundle(bundle_dir), SENSOR_FIRMWARE_ENV)
        self._append_log(f"Flashing environment: {env.name} ({env.chip})")
        if not env.segments:
            raise _FlashFailedError("Firmware manifest has no segments to flash")

        images: list[str] = []
        partition_table: bytes | None = None
        for segment in env.segments:
            path = bundle_dir / segment.file
            images += [segment.offset, str(path)]
            if path.name == "partitions.bin":
                partition_table = path.read_bytes()
        if partition_table is None:
            raise ValueError("Firmware bundle has no partitions.bin to place the Wi-Fi settings")
        return env, images, partition_table
