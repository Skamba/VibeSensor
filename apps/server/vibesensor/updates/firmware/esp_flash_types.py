"""ESP flash state, API payload shapes, and service protocols."""

from __future__ import annotations

import asyncio
import enum
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, TypedDict

__all__ = [
    "SENSOR_FIRMWARE_ENV",
    "EspFlashHistoryEntry",
    "EspFlashState",
    "EspFlashStatus",
    "FlashCommandRunner",
    "FlashLogResponse",
    "SerialPortInfo",
    "SerialPortProvider",
]

# The PlatformIO env built for the supported sensor (M5Stack ATOM Lite,
# ESP32-PICO-D4); the default env in firmware/esp/platformio.ini. Release
# bundles may carry other envs too, so the flasher picks this one by name.
SENSOR_FIRMWARE_ENV = "m5stack_atom"


class EspFlashState(enum.StrEnum):
    """State machine values for an ESP32 flash job."""

    idle = "idle"
    running = "running"
    success = "success"
    failed = "failed"
    cancelled = "cancelled"


class FlashLogResponse(TypedDict):
    """Response shape for the flash log polling endpoint."""

    from_index: int
    next_index: int
    lines: list[str]


@dataclass
class SerialPortInfo:
    """Metadata about a detected serial port (USB device)."""

    port: str
    description: str = ""
    vid: int | None = None
    pid: int | None = None
    serial_number: str | None = None


@dataclass
class EspFlashHistoryEntry:
    """Record of a completed or cancelled ESP32 flash job."""

    job_id: int
    state: EspFlashState
    selected_port: str | None
    auto_detect: bool
    started_at: float
    finished_at: float | None
    exit_code: int | None
    error: str | None


@dataclass
class EspFlashStatus:
    """Current real-time status of the ESP32 flash manager."""

    state: EspFlashState = EspFlashState.idle
    phase: str = "idle"
    job_id: int | None = None
    selected_port: str | None = None
    auto_detect: bool = False
    started_at: float | None = None
    finished_at: float | None = None
    last_success_at: float | None = None
    exit_code: int | None = None
    error: str | None = None
    log_count: int = 0


class SerialPortProvider(Protocol):
    """Serial port discovery abstraction for testability."""

    async def list_ports(self) -> list[SerialPortInfo]: ...


class FlashCommandRunner(Protocol):
    """Process runner abstraction for streaming command output."""

    async def run(
        self,
        args: list[str],
        *,
        cwd: str,
        line_cb: Callable[[str], None],
        cancel_event: asyncio.Event,
        timeout_s: float | None = None,
    ) -> int: ...
