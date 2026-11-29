"""Client listing, location assignment, identification, and removal endpoints."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException

from vibesensor.domain.locations import all_locations
from vibesensor.ingest.client_payloads import snapshot_for_api
from vibesensor.ingest.protocol_messages import client_id_mac
from vibesensor.settings.location_assignment_validator import (
    LocationConflictError,
    UnknownLocationError,
)
from vibesensor.settings.sensor_metadata import resolve_sensor_presentation
from vibesensor.web._helpers import (
    OpenAPIResponses,
    normalize_client_id_or_400,
)
from vibesensor.web.error_boundary import http_exception_for_value_error
from vibesensor.web.models.clients import (
    ClientLocationsResponse,
    ClientsResponse,
    IdentifyRequest,
    IdentifyResponse,
    LocationOptionResponse,
    RemoveClientResponse,
    SetClientLocationResponse,
    SetLocationRequest,
)

if TYPE_CHECKING:
    from vibesensor.ingest.registry import ClientRegistry
    from vibesensor.ingest.udp_control_tx import UDPControlPlane
    from vibesensor.settings.sensor_settings import SensorSettingsService
    from vibesensor.updates.firmware.esp_flash_manager import EspFlashManager

_IDENTIFY_CLIENT_RESPONSES: OpenAPIResponses = {
    400: {"description": "Invalid sensor identifier."},
    404: {"description": "Sensor not found."},
    503: {"description": "Sensor is known but not currently reachable."},
}

_SET_CLIENT_LOCATION_RESPONSES: OpenAPIResponses = {
    400: {"description": "Invalid sensor identifier or unknown location code."},
    404: {"description": "Sensor not found."},
    409: {"description": "Requested location is already assigned to another sensor."},
}

_REMOVE_CLIENT_RESPONSES: OpenAPIResponses = {
    400: {"description": "Invalid sensor identifier."},
    404: {"description": "Sensor not found."},
}


def create_client_routes(
    registry: ClientRegistry,
    control_plane: UDPControlPlane,
    sensor_settings: SensorSettingsService,
    esp_flash_manager: EspFlashManager,
) -> APIRouter:
    """Create and return the client-management API routes."""
    router = APIRouter(tags=["clients"])

    @router.get("/api/clients", response_model=ClientsResponse)
    async def get_clients() -> ClientsResponse:
        """List known sensor clients with their live connection state."""
        return ClientsResponse(
            clients=snapshot_for_api(
                registry,
                bundled_firmware_version=esp_flash_manager.bundled_firmware_version(),
                sensor_metadata_reader=sensor_settings,
            ),
        )

    @router.get("/api/client-locations", response_model=ClientLocationsResponse)
    async def get_client_locations() -> ClientLocationsResponse:
        """List the supported sensor location codes that operators can assign to clients."""
        return ClientLocationsResponse(
            locations=[
                LocationOptionResponse.model_validate(location) for location in all_locations()
            ]
        )

    @router.post(
        "/api/clients/{client_id}/identify",
        response_model=IdentifyResponse,
        responses=_IDENTIFY_CLIENT_RESPONSES,
    )
    async def identify_client(client_id: str, req: IdentifyRequest) -> IdentifyResponse:
        """Send a temporary identify/blink command so an operator can find a sensor physically."""
        normalized = normalize_client_id_or_400(client_id)
        # Distinguish "sensor never seen" (404) from "sensor known but not
        # currently connected" (503) so callers can react appropriately.
        if registry.get(normalized) is None:
            raise HTTPException(status_code=404, detail="Sensor not found")
        ok, cmd_seq = control_plane.send_identify(normalized, req.duration_ms)
        if not ok:
            raise HTTPException(status_code=503, detail="Sensor is not currently reachable")
        return IdentifyResponse(status="sent", cmd_seq=cmd_seq)

    @router.post(
        "/api/clients/{client_id}/location",
        response_model=SetClientLocationResponse,
        responses=_SET_CLIENT_LOCATION_RESPONSES,
    )
    async def set_client_location(
        client_id: str,
        req: SetLocationRequest,
    ) -> SetClientLocationResponse:
        """Assign or clear the logical location for a sensor and persist the updated mapping."""
        normalized_client_id = normalize_client_id_or_400(client_id)
        record = registry.get(normalized_client_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Sensor not found")
        try:
            stored = await asyncio.to_thread(
                sensor_settings.assign_sensor_location,
                normalized_client_id,
                req.location_code,
            )
        except UnknownLocationError as exc:
            raise http_exception_for_value_error(exc, status_code=400) from exc
        except LocationConflictError as exc:
            raise http_exception_for_value_error(exc, status_code=409) from exc
        name, location_code = resolve_sensor_presentation(
            sensor_id=normalized_client_id,
            sensors_by_mac=stored,
            fallback_name=record.name,
        )
        return SetClientLocationResponse(
            id=normalized_client_id,
            mac_address=client_id_mac(normalized_client_id),
            location_code=location_code,
            name=name,
        )

    @router.delete(
        "/api/clients/{client_id}",
        response_model=RemoveClientResponse,
        responses=_REMOVE_CLIENT_RESPONSES,
    )
    async def remove_client(client_id: str) -> RemoveClientResponse:
        """Remove a disconnected sensor and release its assigned location."""
        normalized_client_id = normalize_client_id_or_400(client_id)
        removed = await asyncio.to_thread(registry.remove_client, normalized_client_id)
        # A removed sensor can no longer be addressed by the location route, so a
        # location left assigned here would block its replacement with a 409.
        released = await asyncio.to_thread(
            sensor_settings.release_sensor_location,
            normalized_client_id,
        )
        if not (removed or released):
            raise HTTPException(status_code=404, detail="Sensor not found")
        return RemoveClientResponse(id=normalized_client_id, status="removed")

    return router
