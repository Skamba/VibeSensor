"""Speed-source settings routes."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException

from vibesensor.speed.speed_source_config import SpeedSourcePayload, SpeedSourceUpdatePayload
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

        return _speed_source_response(speed_source_settings.get_speed_source())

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
        payload = _speed_source_update(req)
        try:
            result = await asyncio.to_thread(
                speed_source_settings.update_speed_source,
                payload,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _speed_source_response(result)

    @router.get("/api/settings/speed-source/status", response_model=SpeedSourceStatusResponse)
    async def get_speed_source_status() -> SpeedSourceStatusResponse:
        """Return the live selected-speed-source connection state and effective speed status."""

        return SpeedSourceStatusResponse.model_validate(
            speed_source.status_snapshot(), from_attributes=True
        )

    return router


def _speed_source_update(req: SpeedSourceRequest) -> SpeedSourceUpdatePayload:
    """The fields *req* gives, under the settings store's keys."""

    update: SpeedSourceUpdatePayload = {}
    if req.speed_source is not None:
        update["speedSource"] = req.speed_source
    if req.manual_speed_kph is not None:
        update["manualSpeedKph"] = req.manual_speed_kph
    if req.stale_timeout_s is not None:
        update["staleTimeoutS"] = req.stale_timeout_s
    if req.obd_device_mac is not None:
        update["obdDeviceMac"] = req.obd_device_mac
    if req.obd_device_name is not None:
        update["obdDeviceName"] = req.obd_device_name
    return update


def _speed_source_response(payload: SpeedSourcePayload) -> SpeedSourceResponse:
    return SpeedSourceResponse(
        speed_source=payload["speedSource"],
        manual_speed_kph=payload["manualSpeedKph"],
        stale_timeout_s=payload["staleTimeoutS"],
        obd_device_mac=payload.get("obdDeviceMac"),
        obd_device_name=payload.get("obdDeviceName"),
    )
