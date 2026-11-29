"""Sensor-management HTTP API models."""

from __future__ import annotations

from pydantic import BaseModel, Field

from vibesensor.ingest.sensor_payloads import SensorApiRow
from vibesensor.web.models.base import FrozenBase


class IdentifyRequest(FrozenBase):
    """Request body for the ``/api/sensors/{id}/identify`` endpoint."""

    duration_ms: int = Field(default=1500, ge=100, le=60_000)


class SetLocationRequest(FrozenBase):
    """Request body for setting the sensor location code."""

    location_code: str = Field(min_length=0, max_length=64)


class SensorsResponse(BaseModel):
    """Response body listing known sensors and their live connection state."""

    sensors: list[SensorApiRow]


class LocationOptionResponse(BaseModel):
    """A single sensor-location option (code + human-readable label)."""

    code: str
    label: str


class SensorLocationsResponse(BaseModel):
    """Response body with available sensor-location options."""

    locations: list[LocationOptionResponse]


class IdentifyResponse(BaseModel):
    """Response body for a sensor identify (blink) command."""

    status: str
    cmd_seq: int | None = None


class SetSensorLocationResponse(BaseModel):
    """Response body confirming the new location assignment for a sensor."""

    id: str
    mac_address: str
    location_code: str
    name: str


class RemoveSensorResponse(BaseModel):
    """Response body confirming removal of a disconnected sensor."""

    id: str
    status: str
