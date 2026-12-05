"""Live WebSocket payload projection from runtime collaborators."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from vibesensor.common.time_utils import utc_now_iso
from vibesensor.common.units import MPS_TO_KMH
from vibesensor.domain.engine_profile import engine_orders
from vibesensor.ingest.sensor_payloads import snapshot_for_api
from vibesensor.live.order_hearing import OrderHearing
from vibesensor.live.payload_types import SCHEMA_VERSION, LiveWsPayload
from vibesensor.live.processing_loop import STALE_DATA_AGE_S
from vibesensor.live.rotational_speeds import (
    build_rotational_speeds_payload,
    rotational_basis_speed_source,
)

if TYPE_CHECKING:
    from vibesensor.ingest.registry import SensorRegistry
    from vibesensor.live.processor import SignalProcessor
    from vibesensor.settings.car_settings import CarSettingsService
    from vibesensor.settings.sensor_settings import SensorSettingsService
    from vibesensor.settings.speed_source_settings import SpeedSourceSettingsService
    from vibesensor.speed.source_coordinator import SpeedSourceService


class LiveWsPayloadProjector:
    """Project runtime state into the shared live WebSocket payload."""

    __slots__ = (
        "_bundled_firmware_version",
        "_gps_enabled",
        "_gps_monitor",
        "_order_hearing",
        "_processor",
        "_registry",
        "_sensor_metadata_reader",
        "_settings_reader",
        "_speed_source_reader",
    )

    def __init__(
        self,
        *,
        registry: SensorRegistry,
        processor: SignalProcessor,
        gps_monitor: SpeedSourceService,
        gps_enabled: bool,
        settings_reader: CarSettingsService,
        speed_source_reader: SpeedSourceSettingsService,
        bundled_firmware_version: Callable[[], str],
        sensor_metadata_reader: SensorSettingsService | None = None,
    ) -> None:
        self._bundled_firmware_version = bundled_firmware_version
        self._gps_enabled = gps_enabled
        self._registry = registry
        self._processor = processor
        self._gps_monitor = gps_monitor
        self._sensor_metadata_reader = sensor_metadata_reader
        self._settings_reader = settings_reader
        self._speed_source_reader = speed_source_reader
        self._order_hearing = OrderHearing()

    def build_shared_payload(self, *, include_heavy: bool) -> LiveWsPayload:
        """Assemble the shared live payload before per-subscriber selection."""

        sensors = snapshot_for_api(
            self._registry,
            bundled_firmware_version=self._bundled_firmware_version(),
            sensor_metadata_reader=self._sensor_metadata_reader,
        )
        sensor_ids = [sensor["id"] for sensor in sensors]
        fresh_ids = self._processor.sensors_with_recent_data(
            sensor_ids,
            max_age_s=STALE_DATA_AGE_S,
        )

        resolution = self._gps_monitor.resolve_speed()
        speed_mps = resolution.speed_mps
        analysis_settings_snapshot = self._settings_reader.analysis_settings_snapshot()
        car = self._settings_reader.active_car_snapshot()
        speed_source = self._speed_source_reader.speed_source_config()
        basis = rotational_basis_speed_source(
            str(speed_source.speed_source),
            gps_enabled=self._gps_enabled,
            resolution_source=resolution.source,
        )
        rotational_speeds = build_rotational_speeds_payload(
            basis_speed_source=basis,
            speed_mps=speed_mps,
            measured_engine_rpm=self._gps_monitor.engine_rpm,
            analysis_settings=analysis_settings_snapshot,
            engine_orders=engine_orders(car.engine_profile if car is not None else None),
        )
        bands = rotational_speeds["order_bands"] or []
        now_s = time.monotonic()
        # Every streaming sensor's spectrum, bands or not: at a stop there are
        # none, and a sensor missing here loses the fixed tones placed over
        # the drive so far, so a buzz would be heard as an order afterwards.
        self._order_hearing.update(
            now_s,
            None if speed_mps is None else speed_mps * MPS_TO_KMH,
            bands,
            self._processor.latest_spectra(fresh_ids),
        )
        for band in bands:
            heard_at = self._order_hearing.heard_at(band["key"])
            if heard_at:
                band["heard_at"] = heard_at
        payload: LiveWsPayload = {
            "schema_version": SCHEMA_VERSION,
            "server_time": utc_now_iso(),
            "speed_mps": speed_mps,
            "sensors": sensors,
            "selected_sensor_id": None,
            "rotational_speeds": rotational_speeds,
        }
        if include_heavy:
            payload["spectra"] = self._processor.multi_spectrum_payload(fresh_ids)
        return payload
