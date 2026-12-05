"""Settings and analysis-configuration HTTP API models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.settings.settings_types import LanguageCode, SpeedUnitCode
from vibesensor.speed.speed_source_config import ResolvedSpeedSource
from vibesensor.web.models.base import FrozenBase


class AnalysisSettingsRequest(FrozenBase):
    """Request body for updating vehicle analysis settings (tire geometry, gear ratios, etc.)."""

    tire_width_mm: float | None = Field(default=None, gt=0)
    tire_aspect_pct: float | None = Field(default=None, gt=0)
    rim_in: float | None = Field(default=None, gt=0)
    front_tire_width_mm: float | None = Field(default=None, gt=0)
    front_tire_aspect_pct: float | None = Field(default=None, gt=0)
    front_rim_in: float | None = Field(default=None, gt=0)
    rear_tire_width_mm: float | None = Field(default=None, gt=0)
    rear_tire_aspect_pct: float | None = Field(default=None, gt=0)
    rear_rim_in: float | None = Field(default=None, gt=0)
    default_axle_for_speed: Literal["front", "rear", "average"] | None = None
    final_drive_ratio: float | None = Field(default=None, gt=0)
    current_gear_ratio: float | None = Field(default=None, gt=0)
    speed_uncertainty_pct: float | None = Field(default=None, ge=0)
    tire_diameter_uncertainty_pct: float | None = Field(default=None, ge=0)
    final_drive_uncertainty_pct: float | None = Field(default=None, ge=0)
    gear_uncertainty_pct: float | None = Field(default=None, ge=0)
    tire_deflection_factor: float | None = Field(default=None, ge=0.85, le=1.0)


class LanguageRequest(FrozenBase):
    """Request body for changing the UI language."""

    language: LanguageCode


class SpeedUnitRequest(FrozenBase):
    """Request body for changing the displayed speed unit."""

    speed_unit: SpeedUnitCode


class ActiveCarRequest(FrozenBase):
    """Request body for selecting the active car profile."""

    car_id: str = Field(min_length=1)


class SpeedSourceRequest(FrozenBase):
    """Request body for configuring the speed source (GPS, manual, OBD2, etc.)."""

    speed_source: SpeedSourceKind | None = None
    manual_speed_kph: float | None = Field(default=None, ge=0, le=500)
    stale_timeout_s: float | None = Field(default=None, ge=3, le=120)
    obd_device_mac: str | None = Field(default=None, min_length=1, max_length=64)
    obd_device_name: str | None = Field(default=None, min_length=1, max_length=128)


class SpeedSourceResponse(BaseModel):
    """Response body for the current speed-source configuration."""

    speed_source: SpeedSourceKind
    manual_speed_kph: float | None
    stale_timeout_s: float
    obd_device_mac: str | None = None
    obd_device_name: str | None = None


class SpeedSourceStatusResponse(BaseModel):
    """Response body for the live GPS/speed-source connection status."""

    gps_enabled: bool
    connection_state: str
    device: str | None = Field(
        description="The receiver gpsd reads (its device path); `null` while gpsd has none."
    )
    fix_wait_s: float | None = Field(
        description=(
            "Seconds the receiver has been waiting for a fix; `null` with a fix or no receiver."
        )
    )
    fix_mode: int | None
    fix_dimension: Literal["3d", "2d", "none"]
    speed_confidence: Literal["low", "medium", "high"]
    epx_m: float | None
    epy_m: float | None
    epv_m: float | None
    last_update_age_s: float | None
    raw_speed_kmh: float | None
    effective_speed_kmh: float | None
    last_error: str | None
    reconnect_delay_s: float | None
    fallback_active: bool
    speed_source: ResolvedSpeedSource
    stale_timeout_s: float


class ObdPairRequest(FrozenBase):
    """Request body for pairing and selecting a Bluetooth OBD adapter."""

    mac_address: str = Field(min_length=1, max_length=64)


class ObdDeviceResponse(BaseModel):
    """Single discovered or configured Bluetooth OBD adapter."""

    mac_address: str
    name: str | None
    paired: bool
    trusted: bool
    connected: bool
    rfcomm_channel: int | None


class ObdScanResponse(BaseModel):
    """Response body for a Bluetooth OBD discovery scan."""

    devices: list[ObdDeviceResponse]


class ObdPairResponse(BaseModel):
    """Response body after pairing and persisting a Bluetooth OBD adapter."""

    configured_device_mac: str
    configured_device_name: str | None
    paired: bool
    trusted: bool
    connected: bool
    rfcomm_channel: int | None


class ObdStatusResponse(BaseModel):
    """Detailed Bluetooth OBD runtime status for diagnostics and field recovery."""

    configured_device_mac: str | None
    configured_device_name: str | None
    connection_state: str
    device_mac: str | None
    device_name: str | None
    paired: bool
    trusted: bool
    connected: bool
    rfcomm_channel: int | None
    last_sample_age_s: float | None
    last_speed_kmh: float | None
    last_rpm: float | None
    rpm_sample_age_s: float | None
    rpm_target_interval_ms: int | None
    rpm_effective_hz: float | None
    request_rtt_ms: float | None
    timeout_count: int
    error_count: int
    poll_mode: str | None
    backoff_active: bool
    last_error: str | None
    last_raw_response: str | None
    reconnect_delay_s: float | None
    debug_hint: str | None


class LanguageResponse(BaseModel):
    """Response body confirming the active UI language."""

    language: str


class SpeedUnitResponse(BaseModel):
    """Response body confirming the active speed unit."""

    speed_unit: SpeedUnitCode


class AnalysisSettingsResponse(BaseModel):
    """Response body reflecting the current validated analysis settings."""

    tire_width_mm: float | None = None
    tire_aspect_pct: float | None = None
    rim_in: float | None = None
    front_tire_width_mm: float | None = None
    front_tire_aspect_pct: float | None = None
    front_rim_in: float | None = None
    rear_tire_width_mm: float | None = None
    rear_tire_aspect_pct: float | None = None
    rear_rim_in: float | None = None
    default_axle_for_speed: Literal["front", "rear", "average"] = "rear"
    final_drive_ratio: float | None = None
    current_gear_ratio: float | None = None
    speed_uncertainty_pct: float
    tire_diameter_uncertainty_pct: float
    final_drive_uncertainty_pct: float
    gear_uncertainty_pct: float
    tire_deflection_factor: float


class BrowserClockRequest(FrozenBase):
    """The browser's clock and IANA time zone, reported when the UI connects."""

    # Up to 2200-01-01: a later reading is no real clock, and setting the
    # system clock past 2262 overflows.
    epoch_ms: int = Field(gt=0, le=7_258_118_400_000)
    time_zone: str | None = Field(default=None, max_length=64)


class BrowserClockResponse(BaseModel):
    """What the server did with the reported clock, and the stored time zone."""

    action: Literal[
        "stepped",
        "within_threshold",
        "ntp_synchronized",
        "sync_state_unknown",
        "recording",
        "already_stepped",
        "not_permitted",
    ]
    offset_s: float
    time_zone: str | None
    runs_corrected: int = Field(ge=0)
    """Runs recorded on the unset clock that this report re-dated; the UI reloads History."""
