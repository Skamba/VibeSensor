"""Typed configuration schema dataclasses for the deployment-specific YAML settings."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "APConfig",
    "AppConfig",
    "GPSConfig",
    "RecordingConfig",
    "ServerConfig",
    "StorageConfig",
    "UDPConfig",
]


@dataclass(frozen=True, slots=True)
class APConfig:
    """Operator-owned Wi-Fi access-point settings (SSID and PSK).

    Interface, connection name, address, and channel are fixed in
    ``vibesensor.hotspot.constants``.
    """

    ssid: str
    psk: str


@dataclass(frozen=True, slots=True)
class ServerConfig:
    """HTTP server bind host and port configuration."""

    host: str
    port: int


@dataclass(frozen=True, slots=True)
class UDPConfig:
    """UDP data and control socket bind configuration."""

    data_host: str
    data_port: int
    control_host: str
    control_port: int


@dataclass(frozen=True, slots=True)
class StorageConfig:
    """Writable runtime file locations (history DB and application log)."""

    history_db_path: Path
    app_log_path: Path | None


@dataclass(frozen=True, slots=True)
class GPSConfig:
    """GPS enable flag and gpsd port (gpsd runs on the Pi itself, ``127.0.0.1``)."""

    gps_enabled: bool
    gpsd_port: int


@dataclass(frozen=True, slots=True)
class RecordingConfig:
    """Recording auto-stop cap (30 minutes outside isolated test runtimes)."""

    max_duration_s: float


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Full application configuration assembled from the YAML config file."""

    ap: APConfig
    server: ServerConfig
    udp: UDPConfig
    storage: StorageConfig
    gps: GPSConfig
    recording: RecordingConfig
    config_path: Path
