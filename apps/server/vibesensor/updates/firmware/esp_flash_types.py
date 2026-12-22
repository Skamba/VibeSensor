"""ESP flash state and API payload shapes."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import TypedDict

__all__ = [
    "SENSOR_FIRMWARE_ENV",
    "EspFlashState",
    "EspFlashStatus",
    "FlashLogResponse",
    "SerialPortInfo",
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
class EspFlashStatus:
    """One ESP32 flash job: live while it runs, then a history entry; idle before the first."""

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
