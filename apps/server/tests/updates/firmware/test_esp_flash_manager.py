from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from test_support.firmware_bundles import write_firmware_bundle
from test_support.nvs_reader import read_nvs_strings

from vibesensor.common.exceptions import UpdateError
from vibesensor.updates.firmware.esp_flash_manager import EspFlashManager
from vibesensor.updates.firmware.esp_flash_types import (
    SerialPortInfo,
)
from vibesensor.updates.firmware.esp_serial import list_serial_ports, resolve_selected_port
from vibesensor.updates.firmware.firmware_bundle import BundleMeta, write_meta
from vibesensor.updates.firmware.firmware_cache import FirmwareCache
from vibesensor.updates.manager import UpdateManager
from vibesensor.updates.models import UpdateRequest
from vibesensor.updates.status.payload_codec import UpdateStateStore
from vibesensor.updates.status.tracker import UpdateStatusTracker

# ── Constants ──

_DEFAULT_PORT = SerialPortInfo(port="/dev/ttyUSB0", description="USB UART")


# ── Test doubles ──


class _FakeRunner:
    def __init__(
        self,
        *,
        hang: bool = False,
        fail_erase: bool = False,
        fail_write: bool = False,
        raise_os_error: bool = False,
    ) -> None:
        self.calls: list[list[str]] = []
        self.nvs_images: dict[str, bytes] = {}
        self.call_cwds: list[str] = []
        self.hang = hang
        self.fail_erase = fail_erase
        self.fail_write = fail_write
        self.raise_os_error = raise_os_error

    async def run(
        self,
        args: list[str],
        *,
        cwd: str,
        line_cb,
        cancel_event: asyncio.Event,
        timeout_s: float | None = None,
    ) -> int:
        self.calls.append(list(args))
        if "write_flash" in args:
            # The NVS image lives in a temp dir only for the duration of the write.
            self.nvs_images = {
                offset: Path(path).read_bytes()
                for offset, path in zip(args[-2::-2], args[-1::-2], strict=False)
                if path.endswith("wifi_nvs.bin")
            }
        self.call_cwds.append(str(cwd))
        line_cb(f"running {' '.join(args)}")
        if self.raise_os_error:
            raise OSError("serial port disappeared")
        if self.hang:
            while not cancel_event.is_set():
                await asyncio.sleep(0.05)
            return 130
        if self.fail_erase and "erase_flash" in args:
            line_cb("HTTPClientError: ")
            return 1
        if self.fail_write and "write_flash" in args:
            return 1
        return 0


# ── Helpers ──


def _assert_no_platformio_invocation(calls: list[list[str]]) -> None:
    for call in calls:
        cmd_name = Path(call[0]).name.lower() if call else ""
        assert cmd_name not in {"pio", "platformio"}, f"PlatformIO invoked: {call}"
        if len(call) > 2:
            assert call[1:3] != ["-m", "platformio"], f"PlatformIO module invoked: {call}"


def _make_cache(tmp_path: Path, *, with_current: bool = False, with_baseline: bool = False) -> Path:
    """Create a firmware cache directory with optional current/baseline bundles."""
    cache_dir = tmp_path / "fw-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    for name, wanted in (("current", with_current), ("baseline", with_baseline)):
        if wanted:
            write_firmware_bundle(cache_dir / name)
            write_meta(cache_dir / name, BundleMeta(tag=f"{name}-tag", source=name))
    return cache_dir


def _build_manager(
    cache_dir: Path,
    *,
    runner: _FakeRunner | None = None,
    ports: list[SerialPortInfo] | None = None,
    wifi_ssid: str = "VibeSensor",
    wifi_psk: str = "",
    update_running: Callable[[], bool] = lambda: False,
) -> tuple[EspFlashManager, _FakeRunner]:
    """Build an ``EspFlashManager`` with sensible defaults for testing."""
    if runner is None:
        runner = _FakeRunner()
    mgr = EspFlashManager(
        wifi_ssid=wifi_ssid,
        wifi_psk=wifi_psk,
        run_command=runner.run,
        list_ports=lambda: ports or [_DEFAULT_PORT],
        firmware_cache=FirmwareCache(cache_dir),
        update_running=update_running,
    )
    return mgr, runner


async def _flash(mgr: EspFlashManager, *, port: str | None = None) -> None:
    """Start a flash job and wait until it ends."""
    mgr.start(port=port, auto_detect=port is None)
    task = mgr.job_task
    assert task is not None
    await task


# ── Fixtures ──


@pytest.fixture
def _patch_esptool_which(monkeypatch) -> None:
    """Patch ``shutil.which`` so ``esptool.py`` resolves to a fake path."""
    monkeypatch.setattr(
        "shutil.which",
        lambda name: "/usr/bin/esptool.py" if name == "esptool.py" else None,
    )


def test_cache_active_bundle_uses_current_over_baseline(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True, with_baseline=True)
    assert FirmwareCache(cache_dir).active_bundle_dir() == cache_dir / "current"


def test_cache_falls_back_to_baseline_when_no_current(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=False, with_baseline=True)
    assert FirmwareCache(cache_dir).active_bundle_dir() == cache_dir / "baseline"


def test_cache_returns_none_when_empty(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path)
    assert FirmwareCache(cache_dir).active_bundle_dir() is None


def test_cache_falls_back_when_current_is_invalid(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True, with_baseline=True)
    (cache_dir / "current" / "flash.json").unlink()
    assert FirmwareCache(cache_dir).active_bundle_dir() == cache_dir / "baseline"


# ── Flash Manager Tests (using cached bundles) ──


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_job_uses_cached_bundle_manifest(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, runner = _build_manager(cache_dir)

    mgr.start(port=None, auto_detect=True)
    assert mgr.status.state.value == "running"
    task = mgr.job_task
    assert task is not None
    await task
    assert mgr.status.state.value == "success"
    assert mgr.status.phase == "done"
    assert mgr.status.last_success_at == mgr.status.finished_at
    assert any("erase_flash" in call for call in runner.calls)
    assert any("write_flash" in call for call in runner.calls)
    assert mgr.history()[0].state == "success"
    _assert_no_platformio_invocation(runner.calls)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_picks_the_sensor_build_by_name_not_manifest_order(tmp_path: Path) -> None:
    # Release manifests list envs alphabetically, so an ESP32-C3 build sorts first.
    cache_dir = tmp_path / "fw-cache"
    bundle_dir = cache_dir / "current"
    write_firmware_bundle(
        bundle_dir,
        environments=(("esp32-c3-devkitm-1", "esp32c3"), ("m5stack_atom", "esp32")),
    )
    mgr, runner = _build_manager(cache_dir)

    await _flash(mgr)

    assert mgr.status.state.value == "success"
    erase_call, write_call = runner.calls
    for call in (erase_call, write_call):
        assert call[call.index("--chip") + 1] == "esp32"
    flash_args = write_call[write_call.index("-z") + 1 :]
    images = dict(zip(flash_args[1::2], flash_args[::2], strict=True))
    assert images == {
        str(bundle_dir / "m5stack_atom" / "bootloader.bin"): "0x1000",
        str(bundle_dir / "m5stack_atom" / "partitions.bin"): "0x8000",
        str(bundle_dir / "m5stack_atom" / "firmware.bin"): "0x10000",
        next(path for path in images if path.endswith("wifi_nvs.bin")): "0x9000",
    }
    assert "Flashing environment: m5stack_atom (esp32)" in mgr.logs_since(after=0)["lines"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_refuses_a_bundle_without_the_sensor_build(tmp_path: Path) -> None:
    cache_dir = tmp_path / "fw-cache"
    write_firmware_bundle(cache_dir / "current", environments=(("esp32-c3-devkitm-1", "esp32c3"),))
    mgr, runner = _build_manager(cache_dir)

    await _flash(mgr)

    assert mgr.status.state.value == "failed"
    assert "no 'm5stack_atom' build (it has: esp32-c3-devkitm-1)" in str(mgr.status.error)
    assert runner.calls == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_writes_the_hotspot_credentials_to_the_nvs_partition(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, runner = _build_manager(cache_dir, wifi_ssid="Workshop", wifi_psk="secret-psk")

    await _flash(mgr)

    assert mgr.status.state.value == "success"
    assert list(runner.nvs_images) == ["0x9000"]
    assert read_nvs_strings(runner.nvs_images["0x9000"]) == {
        "vs_wifi": {"ssid": "Workshop", "psk": "secret-psk"}
    }
    logs = mgr.logs_since(after=0)["lines"]
    assert "Sensor will join hotspot 'Workshop' (password-protected)" in logs
    assert not any("secret-psk" in line for line in logs)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_fails_before_erasing_when_the_password_cannot_be_stored(
    tmp_path: Path,
) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, runner = _build_manager(cache_dir, wifi_psk="p" * 65)

    await _flash(mgr)

    assert mgr.status.state.value == "failed"
    assert "password" in str(mgr.status.error)
    assert runner.calls == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_fails_fast_when_no_firmware_available(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path)
    mgr, _ = _build_manager(cache_dir)

    await _flash(mgr)
    assert mgr.status.state.value == "failed"
    assert "No firmware bundle available" in str(mgr.status.error)
    assert any("updater" in line.lower() for line in mgr.logs_since(after=0)["lines"])


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_fails_when_bundle_metadata_is_corrupt(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    (cache_dir / "current" / "_meta.json").write_text("{not-json", encoding="utf-8")
    mgr, runner = _build_manager(cache_dir)

    await _flash(mgr)

    assert mgr.status.state.value == "failed"
    assert "metadata is corrupt" in str(mgr.status.error)
    assert not any("erase_flash" in call for call in runner.calls)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_single_job_lock_and_cancel(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, _ = _build_manager(cache_dir, runner=_FakeRunner(hang=True))

    mgr.start(port=None, auto_detect=True)
    with pytest.raises(UpdateError, match="already in progress"):
        mgr.start(port="/dev/ttyUSB0", auto_detect=False)
    assert mgr.cancel() is True
    task = mgr.job_task
    assert task is not None
    await task
    assert mgr.status.state.value == "cancelled"
    assert mgr.status.phase == "cancelled"
    assert mgr.history()[0].state == "cancelled"
    assert mgr.history()[0].error == "Flash cancelled by user"


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_multiple_ports_without_choice_fails_actionably(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    two_ports = [
        SerialPortInfo(port="/dev/ttyUSB0", description="USB A"),
        SerialPortInfo(port="/dev/ttyUSB1", description="USB B"),
    ]
    mgr, runner = _build_manager(cache_dir, ports=two_ports)

    await _flash(mgr)
    assert mgr.status.state.value == "failed"
    assert runner.calls == []
    assert "Multiple serial ports" in str(mgr.status.error)


@pytest.mark.asyncio
async def test_flash_uses_python_module_fallback_when_esptool_binary_missing(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    monkeypatch.setattr(
        "importlib.util.find_spec",
        lambda name: SimpleNamespace() if name == "esptool" else None,
    )
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, runner = _build_manager(cache_dir)

    await _flash(mgr)
    assert mgr.status.state.value == "success"
    assert any(call[1:3] == ["-m", "esptool"] for call in runner.calls)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_fails_when_esptool_erase_step_fails(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, runner = _build_manager(cache_dir, runner=_FakeRunner(fail_erase=True))

    await _flash(mgr)
    assert mgr.status.state.value == "failed"
    assert mgr.status.phase == "failed"
    assert mgr.status.error == "Flash erase step failed"
    assert mgr.status.phase == "failed"
    assert mgr.history()[0].state == "failed"
    assert mgr.history()[0].error == "Flash erase step failed"
    assert any("erase_flash" in " ".join(call) for call in runner.calls)
    assert not any("write_flash" in " ".join(call) for call in runner.calls)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_fails_cleanly_for_operational_os_errors(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, _runner = _build_manager(cache_dir, runner=_FakeRunner(raise_os_error=True))

    await _flash(mgr)
    assert mgr.status.state.value == "failed"
    assert mgr.status.error == "Flash failed: serial port disappeared"
    assert "serial port disappeared" in " ".join(mgr.logs_since(after=0)["lines"])


class _VerboseRunner(_FakeRunner):
    """esptool printing *line_count* lines per command, a batch at a time."""

    def __init__(self, line_count: int) -> None:
        super().__init__()
        self.line_count = line_count

    async def run(self, args, *, cwd, line_cb, cancel_event, timeout_s=None) -> int:  # type: ignore[no-untyped-def]
        command = "erase" if "erase_flash" in args else "write"
        for index in range(self.line_count):
            line_cb(f"{command} {index}")
            if index % 50 == 49:
                await asyncio.sleep(0)
        return await super().run(
            args, cwd=cwd, line_cb=line_cb, cancel_event=cancel_event, timeout_s=timeout_s
        )


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_a_client_polling_a_long_flash_log_gets_every_line_in_order(
    tmp_path: Path,
) -> None:
    """The log keeps its newest lines only; a client polling from its last
    next_index must still get each line once, in order, past that trim."""
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, _runner = _build_manager(cache_dir, runner=_VerboseRunner(line_count=2500))
    received: list[str] = []
    next_indices: list[int] = []

    def poll() -> None:
        page = mgr.logs_since(next_indices[-1] if next_indices else 0)
        received.extend(page["lines"])
        next_indices.append(page["next_index"])

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    while not task.done():
        poll()
        await asyncio.sleep(0)
    poll()

    assert mgr.status.state.value == "success"
    erase_lines = [line for line in received if line.startswith("erase ")]
    write_lines = [line for line in received if line.startswith("write ")]
    assert erase_lines == [f"erase {index}" for index in range(2500)]
    assert write_lines == [f"write {index}" for index in range(2500)]
    assert next_indices == sorted(next_indices)
    assert mgr.status.log_count == next_indices[-1]


def test_pyserial_ports_keep_the_usb_ids_auto_detect_relies_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    from types import ModuleType, SimpleNamespace

    # pyserial's ListPortInfo attributes; pyserial itself comes with the [esp] extra.
    rows = [
        SimpleNamespace(
            device="/dev/ttyAMA0", description="ttyAMA0", vid=None, pid=None, serial_number=None
        ),
        SimpleNamespace(device="", description="ghost", vid=None, pid=None, serial_number=None),
        SimpleNamespace(
            device="/dev/ttyACM0",
            description="USB JTAG/serial debug unit",
            vid=0x303A,
            pid=0x1001,
            serial_number="",
        ),
    ]
    list_ports = ModuleType("serial.tools.list_ports")
    list_ports.comports = lambda: rows  # type: ignore[attr-defined]
    tools = ModuleType("serial.tools")
    tools.list_ports = list_ports  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "serial", ModuleType("serial"))
    monkeypatch.setitem(sys.modules, "serial.tools", tools)
    monkeypatch.setitem(sys.modules, "serial.tools.list_ports", list_ports)

    ports = list_serial_ports()

    assert ports == [
        SerialPortInfo(port="/dev/ttyAMA0", description="ttyAMA0"),
        SerialPortInfo(
            port="/dev/ttyACM0", description="USB JTAG/serial debug unit", vid=0x303A, pid=0x1001
        ),
    ]
    assert resolve_selected_port(None, ports) == "/dev/ttyACM0"


# What pyserial lists for the Pi's own UART (subsystem "amba"): its name, no USB ids.
_PI_UART = SerialPortInfo(port="/dev/ttyAMA0", description="ttyAMA0")
_ESP = SerialPortInfo(port="/dev/ttyACM0", description="USB JTAG", vid=0x303A)
_GPS_MOUSE = SerialPortInfo(
    port="/dev/ttyUSB0", description="USB-Serial Controller", vid=0x067B, pid=0x2303
)


@pytest.mark.parametrize(
    ("selected", "ports", "chosen"),
    [
        pytest.param(None, [_PI_UART, _ESP], "/dev/ttyACM0", id="never-the-pis-own-uart"),
        pytest.param(None, [_GPS_MOUSE, _ESP], "/dev/ttyACM0", id="never-the-gps-gpsd-owns"),
        pytest.param("/dev/ttyACM0", [_PI_UART, _ESP], "/dev/ttyACM0", id="selected"),
        pytest.param("/dev/ttyUSB0", [_GPS_MOUSE], "/dev/ttyUSB0", id="selected-gps-chip"),
    ],
)
def test_the_port_to_flash(selected: str | None, ports: list[SerialPortInfo], chosen: str) -> None:
    assert resolve_selected_port(selected, ports) == chosen


@pytest.mark.parametrize(
    ("selected", "ports", "error"),
    [
        pytest.param(None, [_PI_UART], "No ESP board detected", id="pi-uart-only"),
        pytest.param(None, [_GPS_MOUSE], "Left to gpsd .*: /dev/ttyUSB0;", id="gps-only"),
        pytest.param(
            "/dev/ttyUSB3", [_ESP], "Selected serial port /dev/ttyUSB3 not found", id="gone"
        ),
    ],
)
def test_no_port_to_flash(selected: str | None, ports: list[SerialPortInfo], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        resolve_selected_port(selected, ports)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_a_failed_firmware_write_fails_the_flash_after_the_erase(tmp_path: Path) -> None:
    mgr, runner = _build_manager(
        _make_cache(tmp_path, with_current=True), runner=_FakeRunner(fail_write=True)
    )

    await _flash(mgr)

    assert mgr.status.state.value == "failed"
    assert (mgr.status.exit_code, mgr.status.error) == (1, "Firmware flash failed")
    assert [step for call in runner.calls for step in call if step.endswith("_flash")] == [
        "erase_flash",
        "write_flash",
    ]
    assert mgr.history()[0].error == "Firmware flash failed"


@pytest.mark.asyncio
async def test_without_esptool_the_flash_fails_before_touching_the_board(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: None)
    mgr, runner = _build_manager(_make_cache(tmp_path, with_current=True))

    await _flash(mgr)

    assert mgr.status.state.value == "failed"
    assert (mgr.status.exit_code, mgr.status.error) == (127, "esptool is not installed")
    assert runner.calls == []
    assert "Install esptool" in " ".join(mgr.logs_since(after=0)["lines"])


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_a_server_shutdown_mid_flash_records_the_flash_as_cancelled(tmp_path: Path) -> None:
    mgr, runner = _build_manager(
        _make_cache(tmp_path, with_current=True), runner=_FakeRunner(hang=True)
    )
    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    while not runner.calls:
        await asyncio.sleep(0.01)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert mgr.status.state.value == "cancelled"
    assert (mgr.status.exit_code, mgr.status.error) == (130, "Flash cancelled (server shutdown)")
    assert mgr.history()[0].state == "cancelled"


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_history_keeps_the_ten_latest_attempts_newest_first(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, runner = _build_manager(cache_dir)
    for attempt in range(12):
        runner.fail_write = attempt % 2 == 1
        await _flash(mgr)

    history = mgr.history()
    assert len(history) == 10
    # Attempt 11 (failed) is newest; attempts 0 and 1 have dropped off.
    assert [entry.state for entry in history[:2]] == ["failed", "success"]
    assert [entry.state for entry in history].count("failed") == 5


@pytest.mark.parametrize(
    ("keep", "error"),
    [
        (lambda _segment: False, "Firmware manifest has no segments to flash"),
        (
            lambda segment: not segment["file"].endswith("partitions.bin"),
            "Firmware bundle has no partitions.bin to place the Wi-Fi settings",
        ),
    ],
    ids=["no-segments", "no-partition-table"],
)
@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_a_bundle_that_cannot_be_flashed_whole_fails_before_the_board_is_erased(
    tmp_path: Path, keep, error: str
) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    manifest_path = cache_dir / "current" / "flash.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for environment in manifest["environments"]:
        environment["segments"] = [s for s in environment["segments"] if keep(s)]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    mgr, runner = _build_manager(cache_dir)

    await _flash(mgr)

    assert mgr.status.state.value == "failed"
    assert error in str(mgr.status.error)
    assert runner.calls == []


@pytest.mark.asyncio
async def test_esptool_installed_without_the_py_suffix_is_used(tmp_path: Path, monkeypatch) -> None:
    """Some installs provide the command only as ``esptool``."""
    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/local/bin/esptool" if name == "esptool" else None
    )
    mgr, runner = _build_manager(_make_cache(tmp_path, with_current=True))

    await _flash(mgr)

    assert mgr.status.state.value == "success"
    assert runner.calls and all(call[0] == "/usr/local/bin/esptool" for call in runner.calls)


class _CancelDuringWriteRunner(_FakeRunner):
    """The user presses Cancel while the final write is running."""

    def __init__(self) -> None:
        super().__init__()
        self.manager: EspFlashManager | None = None

    async def run(self, args, *, cwd, line_cb, cancel_event, timeout_s=None) -> int:
        if "write_flash" in args and self.manager is not None:
            self.manager.cancel()
        return await super().run(
            args, cwd=cwd, line_cb=line_cb, cancel_event=cancel_event, timeout_s=timeout_s
        )


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_a_cancel_during_the_final_write_is_reported_as_cancelled(tmp_path: Path) -> None:
    runner = _CancelDuringWriteRunner()
    mgr, _ = _build_manager(_make_cache(tmp_path, with_current=True), runner=runner)
    runner.manager = mgr

    await _flash(mgr)

    assert mgr.status.state.value == "cancelled"
    assert (mgr.status.exit_code, mgr.status.error) == (130, "Flash cancelled by user")
    assert mgr.history()[0].state == "cancelled"


def test_the_manager_reports_the_sensor_firmware_version_it_would_flash(tmp_path: Path) -> None:
    cache_dir = tmp_path / "fw-cache"
    write_firmware_bundle(
        cache_dir / "current",
        environments=(("m5stack_atom", "esp32"),),
        firmware_version="fw-20261201.0900+0123456789ab",
    )
    mgr, _ = _build_manager(cache_dir)

    assert mgr.bundled_firmware_version() == "fw-20261201.0900+0123456789ab"
    assert _build_manager(tmp_path / "empty")[0].bundled_firmware_version() == ""


# ── Update and flash exclusion ──


def _update_and_flash(
    tmp_path: Path, release_update: asyncio.Event
) -> tuple[UpdateManager, EspFlashManager]:
    """An update manager and a hanging flash manager, wired to each other as composition does."""

    async def _update_until_released(*, request: UpdateRequest) -> None:
        await release_update.wait()

    flash, _ = _build_manager(
        _make_cache(tmp_path, with_current=True),
        runner=_FakeRunner(hang=True),
        update_running=lambda: update.running,
    )
    update = UpdateManager(
        status=UpdateStatusTracker(state_store=UpdateStateStore(tmp_path / "update.json")),
        job=SimpleNamespace(run=_update_until_released, recover_interrupted=AsyncMock()),
        usb_status_service=MagicMock(),
        timeout_s=10.0,
        flash_running=lambda: flash.running,
    )
    return update, flash


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_an_update_is_refused_while_a_flash_runs_and_starts_once_it_ends(
    tmp_path: Path,
) -> None:
    release_update = asyncio.Event()
    update, flash = _update_and_flash(tmp_path, release_update)
    flash.start(port=None, auto_detect=True)

    with pytest.raises(UpdateError, match="ESP flash is in progress") as refused:
        update.start(UpdateRequest("TestNet", "pass1234"))
    assert refused.value.status == "conflict"
    assert update.job_task is None

    assert flash.cancel() is True
    flash_task = flash.job_task
    assert flash_task is not None
    await flash_task
    update.start(UpdateRequest("TestNet", "pass1234"))
    assert update.running
    release_update.set()
    update_task = update.job_task
    assert update_task is not None
    await update_task


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_a_flash_is_refused_while_an_update_runs_and_starts_once_it_ends(
    tmp_path: Path,
) -> None:
    release_update = asyncio.Event()
    update, flash = _update_and_flash(tmp_path, release_update)
    update.start(UpdateRequest("TestNet", "pass1234"))

    with pytest.raises(UpdateError, match="system update is in progress") as refused:
        flash.start(port=None, auto_detect=True)
    assert refused.value.status == "conflict"
    assert flash.job_task is None
    assert flash.status.state.value == "idle"

    release_update.set()
    update_task = update.job_task
    assert update_task is not None
    await update_task
    flash.start(port=None, auto_detect=True)
    assert flash.running
    assert flash.cancel() is True
    flash_task = flash.job_task
    assert flash_task is not None
    await flash_task
