from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from test_support.firmware_bundles import write_firmware_bundle
from test_support.nvs_reader import read_nvs_strings
from test_support.routes import iter_api_routes, response_payload

from vibesensor.common.exceptions import ConfigurationError, UpdateError
from vibesensor.updates.firmware.esp_flash_manager import EspFlashManager
from vibesensor.updates.firmware.esp_flash_types import (
    FlashCommandRunner,
    SerialPortInfo,
    SerialPortProvider,
)
from vibesensor.updates.firmware.firmware_cache import FirmwareCache
from vibesensor.updates.firmware.firmware_types import FirmwareCacheConfig
from vibesensor.updates.manager import UpdateManager
from vibesensor.updates.models import UpdateRequest
from vibesensor.updates.status.payload_codec import UpdateStateStore
from vibesensor.updates.status.tracker import UpdateStatusTracker
from vibesensor.web.updates import create_update_routes

# ── Constants ──

_DEFAULT_PORT = SerialPortInfo(port="/dev/ttyUSB0", description="USB UART")


# ── Test doubles ──


class _FakePorts(SerialPortProvider):
    def __init__(self, ports: list[SerialPortInfo]) -> None:
        self._ports = ports

    async def list_ports(self) -> list[SerialPortInfo]:
        return list(self._ports)


class _FakeRunner(FlashCommandRunner):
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
    if with_current:
        write_firmware_bundle(cache_dir / "current")
        meta = {
            "tag": "fw-main-abc1234",
            "asset": "vibesensor-fw-main-abc1234.zip",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "sha256": "abc123",
            "source": "downloaded",
        }
        (cache_dir / "current" / "_meta.json").write_text(
            json.dumps(meta, indent=2),
            encoding="utf-8",
        )
    if with_baseline:
        write_firmware_bundle(cache_dir / "baseline")
        meta = {
            "tag": "baseline",
            "asset": "embedded",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "sha256": "baseline123",
            "source": "baseline",
        }
        (cache_dir / "baseline" / "_meta.json").write_text(
            json.dumps(meta, indent=2),
            encoding="utf-8",
        )
    return cache_dir


def _firmware_cache(cache_dir: Path) -> FirmwareCache:
    """Wrap a cache directory path into a ``FirmwareCache`` instance."""
    return FirmwareCache(FirmwareCacheConfig(cache_dir=str(cache_dir)))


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
        runner=runner,
        port_provider=_FakePorts(ports or [_DEFAULT_PORT]),
        firmware_cache=_firmware_cache(cache_dir),
        update_running=update_running,
    )
    return mgr, runner


def _route_endpoint(router, path: str, method: str):
    for route in iter_api_routes(router.routes):
        if getattr(route, "path", "") == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"Route not found: {path} [{method}]")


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
    assert _firmware_cache(cache_dir).active_bundle_dir() == cache_dir / "current"


def test_cache_falls_back_to_baseline_when_no_current(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=False, with_baseline=True)
    assert _firmware_cache(cache_dir).active_bundle_dir() == cache_dir / "baseline"


def test_cache_returns_none_when_empty(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path)
    assert _firmware_cache(cache_dir).active_bundle_dir() is None


def test_cache_falls_back_when_current_is_invalid(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True, with_baseline=True)
    (cache_dir / "current" / "flash.json").unlink()
    assert _firmware_cache(cache_dir).active_bundle_dir() == cache_dir / "baseline"


# ── Flash Manager Tests (using cached bundles) ──


@pytest.mark.asyncio
async def test_port_discovery_returns_metadata(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    rich_port = SerialPortInfo(
        port="/dev/ttyUSB0",
        description="USB UART",
        vid=6790,
        pid=29987,
        serial_number="abc",
    )
    mgr, _ = _build_manager(cache_dir, ports=[rich_port])
    ports = await mgr.list_ports()
    assert [asdict(port) for port in ports] == [
        {
            "port": "/dev/ttyUSB0",
            "description": "USB UART",
            "vid": 6790,
            "pid": 29987,
            "serial_number": "abc",
        },
    ]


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

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task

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

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task

    assert mgr.status.state.value == "failed"
    assert "no 'm5stack_atom' build (it has: esp32-c3-devkitm-1)" in str(mgr.status.error)
    assert runner.calls == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_writes_the_hotspot_credentials_to_the_nvs_partition(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, runner = _build_manager(cache_dir, wifi_ssid="Workshop", wifi_psk="secret-psk")

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task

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

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task

    assert mgr.status.state.value == "failed"
    assert "password" in str(mgr.status.error)
    assert runner.calls == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_fails_fast_when_no_firmware_available(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path)
    mgr, _ = _build_manager(cache_dir)

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task
    assert mgr.status.state.value == "failed"
    assert "No firmware bundle available" in str(mgr.status.error)
    assert any("updater" in line.lower() for line in mgr.logs_since(after=0)["lines"])


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_fails_when_bundle_metadata_is_corrupt(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    (cache_dir / "current" / "_meta.json").write_text("{not-json", encoding="utf-8")
    mgr, runner = _build_manager(cache_dir)

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task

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
    mgr, _ = _build_manager(cache_dir, ports=two_ports)

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task
    assert mgr.status.state.value == "failed"
    assert "Multiple serial ports" in str(mgr.status.error)


# What pyserial lists for the Pi's own UART (subsystem "amba"): its name, no USB ids.
_PI_UART = SerialPortInfo(port="/dev/ttyAMA0", description="ttyAMA0")


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
@pytest.mark.parametrize(
    ("ports", "chosen", "error"),
    [
        pytest.param([_PI_UART], None, "No ESP board", id="pi-uart-only"),
        pytest.param(
            [_PI_UART, SerialPortInfo(port="/dev/ttyACM0", description="USB JTAG", vid=0x303A)],
            "/dev/ttyACM0",
            None,
            id="pi-uart-and-esp",
        ),
    ],
)
async def test_auto_detect_never_flashes_the_pis_own_serial_port(
    tmp_path: Path, ports: list[SerialPortInfo], chosen: str | None, error: str | None
) -> None:
    """With no ESP plugged in, the Pi's UART (its Bluetooth link) was flashed instead."""
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, runner = _build_manager(cache_dir, ports=ports)

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task

    flashed_ports = {call[call.index("--port") + 1] for call in runner.calls if "--port" in call}
    assert flashed_ports == ({chosen} if chosen else set())
    if error is not None:
        assert mgr.status.state.value == "failed"
        assert error in str(mgr.status.error)


_ESP = SerialPortInfo(port="/dev/ttyACM0", description="USB JTAG", vid=0x303A)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
@pytest.mark.parametrize(
    ("selected", "chosen", "error"),
    [
        pytest.param("/dev/ttyACM0", "/dev/ttyACM0", None, id="listed"),
        pytest.param(
            "/dev/ttyUSB3", None, "Selected serial port /dev/ttyUSB3 not found", id="gone"
        ),
    ],
)
async def test_a_port_the_user_selected_is_flashed_only_while_it_is_there(
    tmp_path: Path, selected: str, chosen: str | None, error: str | None
) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, runner = _build_manager(cache_dir, ports=[_PI_UART, _ESP])

    mgr.start(port=selected, auto_detect=False)
    task = mgr.job_task
    assert task is not None
    await task

    flashed_ports = {call[call.index("--port") + 1] for call in runner.calls if "--port" in call}
    assert flashed_ports == ({chosen} if chosen else set())
    if error is not None:
        assert mgr.status.state.value == "failed"
        assert error in str(mgr.status.error)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_esp_flash_api_lifecycle(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, _ = _build_manager(cache_dir)

    router = create_update_routes(None, mgr)
    start_ep = _route_endpoint(router, "/api/esp-flash/start", "POST")
    status_ep = _route_endpoint(router, "/api/esp-flash/status", "GET")
    logs_ep = _route_endpoint(router, "/api/esp-flash/logs", "GET")
    cancel_ep = _route_endpoint(router, "/api/esp-flash/cancel", "POST")
    history_ep = _route_endpoint(router, "/api/esp-flash/history", "GET")

    await start_ep(type("Req", (), {"port": None, "auto_detect": True})())
    task = mgr.job_task
    assert task is not None
    await task
    assert response_payload(await status_ep())["state"] == "success"
    assert response_payload(await logs_ep(after=0))["next_index"] >= 1
    assert response_payload(await cancel_ep()) == {"cancelled": False}
    assert len(response_payload(await history_ep())["attempts"]) == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_esp_flash_api_rejects_concurrent_start(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, _ = _build_manager(cache_dir, runner=_FakeRunner(hang=True))

    router = create_update_routes(None, mgr)
    start_ep = _route_endpoint(router, "/api/esp-flash/start", "POST")

    req = type("Req", (), {"port": None, "auto_detect": True})()
    await start_ep(req)
    with pytest.raises(HTTPException) as exc_info:
        await start_ep(req)
    assert exc_info.value.status_code == 409
    mgr.cancel()
    task = mgr.job_task
    assert task is not None
    await task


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

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task
    assert mgr.status.state.value == "success"
    assert any(call[1:3] == ["-m", "esptool"] for call in runner.calls)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_fails_when_esptool_erase_step_fails(tmp_path: Path) -> None:
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, runner = _build_manager(cache_dir, runner=_FakeRunner(fail_erase=True))

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task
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

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task
    assert mgr.status.state.value == "failed"
    assert mgr.status.error == "Flash failed: serial port disappeared"
    assert "serial port disappeared" in " ".join(mgr.logs_since(after=0)["lines"])


@pytest.mark.asyncio
@pytest.mark.usefixtures("_patch_esptool_which")
async def test_flash_no_network_access_in_flash_path(tmp_path: Path, monkeypatch) -> None:
    """Flashing must not make any network requests."""
    cache_dir = _make_cache(tmp_path, with_current=True)
    mgr, _ = _build_manager(cache_dir)

    def _block_network(*args, **kwargs):
        raise AssertionError("Network access during flashing is not allowed")

    monkeypatch.setattr("urllib.request.urlopen", _block_network)

    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task
    assert mgr.status.state.value == "success"


# ---------------------------------------------------------------------------
# EspFlashStartRequest model validation (moved from test_api_response_models)
# ---------------------------------------------------------------------------


def test_esp_flash_start_request_requires_port_when_not_auto_detect() -> None:
    """EspFlashStartRequest must reject auto_detect=False with no port."""
    from pydantic import ValidationError

    from vibesensor.web.models.updates import EspFlashStartRequest

    with pytest.raises(ValidationError):
        EspFlashStartRequest(port=None, auto_detect=False)

    with pytest.raises(ValidationError):
        EspFlashStartRequest(port="", auto_detect=False)

    # Valid: auto_detect=False with explicit port
    req = EspFlashStartRequest(port="/dev/ttyUSB0", auto_detect=False)
    assert req.port == "/dev/ttyUSB0"

    # Valid: auto_detect=True without port
    req = EspFlashStartRequest(port=None, auto_detect=True)
    assert req.auto_detect is True


@pytest.mark.asyncio
async def test_esp_flash_start_returns_400_on_configuration_error() -> None:
    """start_esp_flash must map ConfigurationError from esp_flash_manager.start → 400."""
    from unittest.mock import MagicMock

    from vibesensor.web.updates import create_update_routes

    class _ValErrFlashManager:
        async def list_ports(self):
            return []

        def start(self, **_):
            raise ConfigurationError("port is required when auto_detect is False")

        def cancel(self):
            return False

        def logs_since(self, _after):
            return {"lines": [], "next_after": 0}

        def history(self):
            return []

        @property
        def status(self):
            return type("S", (), {"to_dict": lambda self: {}})()

    state = MagicMock()
    state.esp_flash_manager = _ValErrFlashManager()
    router = create_update_routes(state.update_manager, state.esp_flash_manager)

    start_endpoint = None
    for route in iter_api_routes(router.routes):
        path_match = getattr(route, "path", "") == "/api/esp-flash/start"
        method_match = "POST" in getattr(route, "methods", set())
        if path_match and method_match:
            start_endpoint = route.endpoint
            break
    assert start_endpoint is not None

    req = type("R", (), {"port": None, "auto_detect": False})()
    with pytest.raises(HTTPException) as exc_info:
        await start_endpoint(req)
    assert exc_info.value.status_code == 400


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


@pytest.mark.asyncio
async def test_pyserial_ports_keep_the_usb_ids_auto_detect_relies_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    from types import ModuleType, SimpleNamespace

    from vibesensor.updates.firmware.esp_serial import PyserialPortProvider, resolve_selected_port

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

    ports = await PyserialPortProvider().list_ports()

    assert ports == [
        SerialPortInfo(port="/dev/ttyAMA0", description="ttyAMA0"),
        SerialPortInfo(
            port="/dev/ttyACM0", description="USB JTAG/serial debug unit", vid=0x303A, pid=0x1001
        ),
    ]
    assert resolve_selected_port(None, ports) == "/dev/ttyACM0"


_GPS_MOUSE = SerialPortInfo(
    port="/dev/ttyUSB0", description="USB-Serial Controller", vid=0x067B, pid=0x2303
)
_ATOM_LITE = SerialPortInfo(
    port="/dev/ttyUSB1", description="FT231X USB UART", vid=0x0403, pid=0x6015
)


def test_auto_detect_never_picks_the_usb_gps_receiver_gpsd_owns() -> None:
    from vibesensor.updates.firmware.esp_serial import resolve_selected_port

    with pytest.raises(ValueError, match="No ESP board detected") as only_gps:
        resolve_selected_port(None, [_GPS_MOUSE])
    assert "/dev/ttyUSB0" in str(only_gps.value)
    assert resolve_selected_port(None, [_GPS_MOUSE, _ATOM_LITE]) == "/dev/ttyUSB1"
    # Chosen explicitly, the GPS chip's port is still flashed.
    assert resolve_selected_port("/dev/ttyUSB0", [_GPS_MOUSE]) == "/dev/ttyUSB0"


async def _flash(mgr: EspFlashManager) -> None:
    mgr.start(port=None, auto_detect=True)
    task = mgr.job_task
    assert task is not None
    await task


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
        update.start("TestNet", "pass1234")
    assert refused.value.status == "conflict"
    assert update.job_task is None

    assert flash.cancel() is True
    flash_task = flash.job_task
    assert flash_task is not None
    await flash_task
    update.start("TestNet", "pass1234")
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
    update.start("TestNet", "pass1234")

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
