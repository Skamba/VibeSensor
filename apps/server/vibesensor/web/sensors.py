"""Sensor listing, location assignment, identification, and removal endpoints."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException

from vibesensor.domain.locations import all_locations
from vibesensor.ingest.protocol_messages import sensor_id_mac
from vibesensor.ingest.sensor_payloads import snapshot_for_api
from vibesensor.settings.location_assignment_validator import (
    LocationConflictError,
    UnknownLocationError,
)
from vibesensor.settings.sensor_metadata import resolve_sensor_presentation
from vibesensor.web._helpers import (
    OpenAPIResponses,
    normalize_sensor_id_or_400,
)
from vibesensor.web.error_boundary import http_exception_for_value_error
from vibesensor.web.models.sensors import (
    IdentifyRequest,
    IdentifyResponse,
    LocationOptionResponse,
    RemoveSensorResponse,
    SensorLocationsResponse,
    SensorsResponse,
    SetLocationRequest,
    SetSensorLocationResponse,
)

if TYPE_CHECKING:
    from vibesensor.ingest.registry import SensorRegistry
    from vibesensor.ingest.udp_control_tx import UDPControlPlane
    from vibesensor.settings.sensor_settings import SensorSettingsService
    from vibesensor.updates.firmware.esp_flash_manager import EspFlashManager

_IDENTIFY_SENSOR_RESPONSES: OpenAPIResponses = {
    400: {"description": "Invalid sensor identifier."},
    404: {"description": "Sensor not found."},
    503: {"description": "Sensor is known but not currently reachable."},
}

_SET_SENSOR_LOCATION_RESPONSES: OpenAPIResponses = {
    400: {"description": "Invalid sensor identifier or unknown location code."},
    404: {"description": "Sensor not found."},
    409: {"description": "Requested location is already assigned to another sensor."},
}

_REMOVE_SENSOR_RESPONSES: OpenAPIResponses = {
    400: {"description": "Invalid sensor identifier."},
    404: {"description": "Sensor not found."},
}


def create_sensor_routes(
    registry: SensorRegistry,
    control_plane: UDPControlPlane,
    sensor_settings: SensorSettingsService,
    esp_flash_manager: EspFlashManager,
) -> APIRouter:
    """Create and return the sensor-management API routes."""
    router = APIRouter(tags=["sensors"])

    @router.get("/api/sensors", response_model=SensorsResponse)
    async def get_sensors() -> SensorsResponse:
        """List known sensors with their live connection state."""
        return SensorsResponse(
            sensors=snapshot_for_api(
                registry,
                bundled_firmware_version=esp_flash_manager.bundled_firmware_version(),
                sensor_metadata_reader=sensor_settings,
            ),
        )

    @router.get("/api/sensor-locations", response_model=SensorLocationsResponse)
    async def get_sensor_locations() -> SensorLocationsResponse:
        """List the supported sensor location codes that operators can assign to sensors."""
        return SensorLocationsResponse(
            locations=[
                LocationOptionResponse.model_validate(location) for location in all_locations()
            ]
        )

    @router.post(
        "/api/sensors/{sensor_id}/identify",
        response_model=IdentifyResponse,
        responses=_IDENTIFY_SENSOR_RESPONSES,
    )
    async def identify_sensor(sensor_id: str, req: IdentifyRequest) -> IdentifyResponse:
        """Send a temporary identify/blink command so an operator can find a sensor physically."""
        normalized = normalize_sensor_id_or_400(sensor_id)
        # Distinguish "sensor never seen" (404) from "sensor known but not
        # currently connected" (503) so callers can react appropriately.
        if registry.get(normalized) is None:
            raise HTTPException(status_code=404, detail="Sensor not found")
        ok, cmd_seq = control_plane.send_identify(normalized, req.duration_ms)
        if not ok:
            raise HTTPException(status_code=503, detail="Sensor is not currently reachable")
        return IdentifyResponse(status="sent", cmd_seq=cmd_seq)

    @router.post(
        "/api/sensors/{sensor_id}/location",
        response_model=SetSensorLocationResponse,
        responses=_SET_SENSOR_LOCATION_RESPONSES,
    )
    async def set_sensor_location(
        sensor_id: str,
        req: SetLocationRequest,
    ) -> SetSensorLocationResponse:
        """Assign or clear the logical location for a sensor and persist the updated mapping."""
        normalized_sensor_id = normalize_sensor_id_or_400(sensor_id)
        record = registry.get(normalized_sensor_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Sensor not found")
        try:
            stored = await asyncio.to_thread(
                sensor_settings.assign_sensor_location,
                normalized_sensor_id,
                req.location_code,
            )
        except UnknownLocationError as exc:
            raise http_exception_for_value_error(exc, status_code=400) from exc
        except LocationConflictError as exc:
            raise http_exception_for_value_error(exc, status_code=409) from exc
        name, location_code = resolve_sensor_presentation(
            sensor_id=normalized_sensor_id,
            sensors_by_mac=stored,
            fallback_name=record.name,
        )
        return SetSensorLocationResponse(
            id=normalized_sensor_id,
            mac_address=sensor_id_mac(normalized_sensor_id),
            location_code=location_code,
            name=name,
        )

    @router.delete(
        "/api/sensors/{sensor_id}",
        response_model=RemoveSensorResponse,
        responses=_REMOVE_SENSOR_RESPONSES,
    )
    async def remove_sensor(sensor_id: str) -> RemoveSensorResponse:
        """Remove a disconnected sensor and release its assigned location."""
        normalized_sensor_id = normalize_sensor_id_or_400(sensor_id)
        removed = await asyncio.to_thread(registry.remove_sensor, normalized_sensor_id)
        # A removed sensor can no longer be addressed by the location route, so a
        # location left assigned here would block its replacement with a 409.
        released = await asyncio.to_thread(
            sensor_settings.release_sensor_location,
            normalized_sensor_id,
        )
        if not (removed or released):
            raise HTTPException(status_code=404, detail="Sensor not found")
        return RemoveSensorResponse(id=normalized_sensor_id, status="removed")

    return router
