"""Speed-source settings routes."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException

from vibesensor.web._helpers import OpenAPIResponses, normalize_mac_or_400
from vibesensor.web.models.settings import (
    SpeedSourceRequest,
    SpeedSourceResponse,
    SpeedSourceStatusResponse,
)

if TYPE_CHECKING:
    from vibesensor.settings.speed_source_settings import SpeedSourceSettingsService
    from vibesensor.speed.source_coordinator import SpeedSourceService


_UPDATE_SPEED_SOURCE_RESPONSES: OpenAPIResponses = {
    400: {"description": "The requested speed-source configuration is invalid."},
}


def create_speed_source_routes(
    speed_source_settings: SpeedSourceSettingsService,
    speed_source: SpeedSourceService,
) -> APIRouter:
    """Create routes for persisted speed-source settings and status."""

    router = APIRouter(tags=["settings"])

    @router.get("/api/settings/speed-source", response_model=SpeedSourceResponse)
    async def get_speed_source() -> SpeedSourceResponse:
        """Return the persisted speed-source configuration used for order tracking."""

        return SpeedSourceResponse.model_validate(
            speed_source_settings.speed_source_config(), from_attributes=True
        )

    @router.put(
        "/api/settings/speed-source",
        response_model=SpeedSourceResponse,
        responses=_UPDATE_SPEED_SOURCE_RESPONSES,
    )
    async def update_speed_source(req: SpeedSourceRequest) -> SpeedSourceResponse:
        """Update the preferred speed source, manual fallback speed, and staleness timeout."""

        if req.obd_device_mac is not None:
            # Rejected here: the settings store reads an invalid MAC as none,
            # which would silently unpair the adapter and leave OBD.
            normalize_mac_or_400(req.obd_device_mac)
        try:
            config = await asyncio.to_thread(
                speed_source_settings.update_speed_source,
                **req.model_dump(exclude_none=True),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return SpeedSourceResponse.model_validate(config, from_attributes=True)

    @router.get("/api/settings/speed-source/status", response_model=SpeedSourceStatusResponse)
    async def get_speed_source_status() -> SpeedSourceStatusResponse:
        """Return the live selected-speed-source connection state and effective speed status."""

        return SpeedSourceStatusResponse.model_validate(
            speed_source.status_snapshot(), from_attributes=True
        )

    return router
