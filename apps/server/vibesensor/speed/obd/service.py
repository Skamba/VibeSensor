"""The Bluetooth OBD-II speed/RPM service.

``run()`` is the background loop: it keeps one ELM327 session open to the
configured adapter while OBD-II is the selected speed source and polls speed and
RPM over it. The other methods read what it observed, apply settings, and scan or
pair adapters for the settings API. The loop runs on the event loop and hands its
blocking adapter calls to threads; the lock guards the state they share with HTTP
and recording threads.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from threading import RLock

from vibesensor.common.failure_utils import bounded_failure_message
from vibesensor.common.operational_errors import OperationalError, ServiceUnavailableError
from vibesensor.common.units import KMH_TO_MPS, MPS_TO_KMH
from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.speed.obd.admin_client import ObdAdminClient
from vibesensor.speed.obd.elm327 import Elm327Session, ObdTransportError
from vibesensor.speed.obd.models import ObdDeviceSnapshot, ObdStatusSnapshot
from vibesensor.speed.obd.polling import ObdPollingCadence, ObdPollResult, execute_poll_plan
from vibesensor.speed.speed_resolution import (
    SpeedResolution,
    effective_connection_state,
    resolve_speed,
)
from vibesensor.speed.speed_source_config import SpeedSourceConfig
from vibesensor.speed.timed_observation import TimedValue, append_timed_value, value_at

__all__ = ["ObdService"]

_RPM_STALE_TIMEOUT_S = 2.0
_INITIAL_RECONNECT_DELAY_S = 1.0
_MAX_RECONNECT_DELAY_S = 30.0
_IDLE_POLL_S = 1.0


class ObdService:
    """Own the OBD-II adapter's connection, its readings and its status."""

    def __init__(
        self,
        *,
        admin_client: ObdAdminClient | None = None,
        session_factory: Callable[[], Elm327Session] = Elm327Session,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        self._admin_client = ObdAdminClient() if admin_client is None else admin_client
        self._session_factory = session_factory
        self._monotonic = monotonic
        self._sleep = sleep
        self._lock = RLock()

        self._config = SpeedSourceConfig()
        self._cadence = ObdPollingCadence()
        self._connection_state = "idle"
        self._reconnect_delay_s = _INITIAL_RECONNECT_DELAY_S
        self._device: ObdDeviceSnapshot | None = None
        self._device_connected = False
        self._speed: TimedValue | None = None
        self._speed_history: tuple[TimedValue, ...] = ()
        self._rpm: TimedValue | None = None
        self._rpm_history: tuple[TimedValue, ...] = ()
        self._last_error: str | None = None
        self._helper_error: str | None = None

        # The open session and the adapter it belongs to; only run() uses them.
        self._session: Elm327Session | None = None
        self._session_mac: str | None = None

    # -- readings and status ---------------------------------------------------

    @property
    def engine_rpm(self) -> float | None:
        with self._lock:
            rpm = self._rpm
        if rpm is None or self._monotonic() - rpm.monotonic_s > _RPM_STALE_TIMEOUT_S:
            return None
        return rpm.value

    def speed_at(self, target_mono_s: float | None) -> float | None:
        """The speed read around *target_mono_s*, if any."""
        with self._lock:
            history = self._speed_history
        return value_at(history, target_mono_s)

    def engine_rpm_at(self, target_mono_s: float | None) -> float | None:
        """The engine RPM read around *target_mono_s*, if any."""
        with self._lock:
            history = self._rpm_history
        return value_at(history, target_mono_s)

    def resolve_speed(self) -> SpeedResolution:
        with self._lock:
            return resolve_speed(
                self._config,
                live_source="obd2",
                connection_state=self._connection_state,
                speed=self._speed,
                now_s=self._monotonic(),
            )

    def status_snapshot(self) -> ObdStatusSnapshot:
        with self._lock:
            now_s = self._monotonic()
            config, cadence, device = self._config, self._cadence, self._device
            speed, rpm = self._speed, self._rpm
            selected = self._selected
            return ObdStatusSnapshot(
                configured_device_mac=config.obd_device_mac,
                configured_device_name=config.obd_device_name,
                connection_state=effective_connection_state(
                    self._connection_state, speed=speed, config=config, now_s=now_s
                ),
                device_mac=(device and device.mac_address) or config.obd_device_mac,
                device_name=(device and device.name) or config.obd_device_name,
                paired=device is not None and device.paired,
                trusted=device is not None and device.trusted,
                connected=self._device_connected,
                rfcomm_channel=None if device is None else device.rfcomm_channel,
                last_sample_age_s=None if speed is None else round(now_s - speed.monotonic_s, 2),
                last_speed_kmh=None if speed is None else round(speed.value * MPS_TO_KMH, 2),
                last_rpm=self.engine_rpm,
                rpm_sample_age_s=(
                    round(now_s - rpm.monotonic_s, 2) if selected and rpm is not None else None
                ),
                rpm_target_interval_ms=(
                    int(round(cadence.rpm_interval_s * 1000.0)) if selected else None
                ),
                rpm_effective_hz=cadence.rpm_effective_hz if selected else None,
                request_rtt_ms=cadence.request_rtt_ms if selected else None,
                timeout_count=cadence.timeout_count,
                error_count=cadence.error_count,
                poll_mode=(
                    cadence.poll_mode
                    if selected and self._connection_state == "connected"
                    else None
                ),
                backoff_active=selected and cadence.backoff_active,
                last_error=self._last_error or self._helper_error,
                last_raw_response=cadence.last_raw_response,
                reconnect_delay_s=(
                    round(self._reconnect_delay_s, 1)
                    if self._connection_state == "disconnected"
                    else None
                ),
                helper_error=self._helper_error,
            )

    # -- settings ----------------------------------------------------------------

    @property
    def _selected(self) -> bool:
        return self._config.speed_source is SpeedSourceKind.OBD2

    def apply_settings(self, config: SpeedSourceConfig) -> None:
        """Take over new speed-source settings; ``run()`` acts on them at its next step."""
        with self._lock:
            adapter_changed = config.obd_device_mac != self._config.obd_device_mac
            self._config = config
            if self._selected and config.obd_device_mac is not None and not adapter_changed:
                return
            # Deselecting OBD idles the service; a missing or changed adapter forces a
            # reconnect. Both forget the previously observed device and its errors.
            self._device = None
            self._helper_error = None
            self._set_connection_state("disconnected" if self._selected else "idle")

    # -- Bluetooth admin ---------------------------------------------------------

    def scan_obd_devices(self) -> list[ObdDeviceSnapshot]:
        return self._admin_client.scan_devices()

    def pair_obd_device(self, mac_address: str) -> ObdDeviceSnapshot:
        return self._admin_client.pair_device(mac_address)

    def refresh_obd_status(self) -> None:
        """Ask BlueZ again whether the configured adapter is paired, trusted and connected."""
        mac_address = self._config.obd_device_mac
        if mac_address is None:
            return
        device: ObdDeviceSnapshot | None = None
        helper_error: str | None = None
        try:
            device = self._admin_client.device_info(mac_address)
        except (OperationalError, OSError) as exc:
            helper_error = bounded_failure_message(exc)
        with self._lock:
            if self._config.obd_device_mac != mac_address:
                return
            self._helper_error = helper_error
            if device is not None:
                self._device = device
                self._device_connected = device.connected

    # -- connection loop -----------------------------------------------------------

    async def run(self) -> None:
        reconnect_delay_s = _INITIAL_RECONNECT_DELAY_S
        try:
            while True:
                config = self._config
                selected = config.speed_source is SpeedSourceKind.OBD2
                mac_address = config.obd_device_mac if selected else None
                if self._session is not None and self._session_mac != mac_address:
                    await self._hang_up()
                if mac_address is None:
                    self._mark_disconnected("No configured Bluetooth OBD adapter", _IDLE_POLL_S)
                    await self._sleep(_IDLE_POLL_S)
                    reconnect_delay_s = _INITIAL_RECONNECT_DELAY_S
                    continue
                if self._session is None:
                    online = await self._connect(mac_address, config, reconnect_delay_s)
                else:
                    online = await self._poll(self._session, reconnect_delay_s)
                if online:
                    reconnect_delay_s = _INITIAL_RECONNECT_DELAY_S
                else:
                    await self._hang_up()
                    await self._sleep(reconnect_delay_s)
                    reconnect_delay_s = min(reconnect_delay_s * 2.0, _MAX_RECONNECT_DELAY_S)
        finally:
            # Cancelled at shutdown or crashed (the supervisor restarts it): either
            # way hang up, since the adapter accepts one RFCOMM link at a time.
            await self._hang_up()

    async def _hang_up(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            await asyncio.to_thread(session.close)

    async def _connect(
        self, mac_address: str, config: SpeedSourceConfig, reconnect_delay_s: float
    ) -> bool:
        """Open a session; ``False`` when that failed."""
        with self._lock:
            if self._selected:
                self._set_connection_state("connecting")
        try:
            session, device = await asyncio.to_thread(self._open_session, mac_address, config)
        except (OperationalError, OSError, ObdTransportError) as exc:
            self._mark_disconnected(str(exc), reconnect_delay_s)
            return False
        # When OBD was deselected meanwhile, the loop's next step hangs up.
        self._session, self._session_mac = session, mac_address
        self.mark_connected(device)
        return True

    def _open_session(
        self, mac_address: str, config: SpeedSourceConfig
    ) -> tuple[Elm327Session, ObdDeviceSnapshot]:
        device = self._admin_client.device_info(mac_address)
        if not device.paired:
            raise ServiceUnavailableError("Configured OBD adapter is not paired")
        if not device.trusted:
            raise ServiceUnavailableError("Configured OBD adapter is not trusted")
        if device.rfcomm_channel is None:
            raise ServiceUnavailableError("Bluetooth OBD adapter exposes no RFCOMM serial channel")
        session = self._session_factory()
        session.connect(mac_address, device.rfcomm_channel)
        try:
            session.initialize()
        except BaseException:
            session.close()
            raise
        name = device.name or config.obd_device_name
        return session, replace(device, name=name, connected=True)

    async def _poll(self, session: Elm327Session, reconnect_delay_s: float) -> bool:
        """Wait until a PID is due and poll it; ``False`` when the connection is lost."""
        with self._lock:
            wait_s = self._cadence.next_wait_s(self._monotonic())
        if wait_s > 0:
            await self._sleep(wait_s)
            return True
        result = await asyncio.to_thread(self._poll_blocking, session)
        return self.apply_poll_result(result, reconnect_delay_s=reconnect_delay_s)

    def _poll_blocking(self, session: Elm327Session) -> ObdPollResult:
        with self._lock:
            plan = self._cadence.plan_poll(self._monotonic())
        return execute_poll_plan(session, plan=plan, monotonic=self._monotonic)

    def apply_poll_result(
        self, result: ObdPollResult, *, reconnect_delay_s: float = _INITIAL_RECONNECT_DELAY_S
    ) -> bool:
        """Record one poll; ``False`` when it lost the connection."""
        with self._lock:
            if not self._selected:
                # A poll that was in flight when OBD was deselected: its reading would
                # mark an adapter connected that the loop has already stopped using,
                # and nothing would set it back to idle.
                return True
            self._cadence.record(result)
            if result.speed is not None and result.speed.value is not None:
                self._speed = TimedValue(
                    result.speed.value * KMH_TO_MPS, result.speed.completed_at_s
                )
                self._speed_history = append_timed_value(self._speed_history, self._speed)
            if result.rpm is not None and result.rpm.value is not None:
                self._rpm = TimedValue(result.rpm.value, result.rpm.completed_at_s)
                self._rpm_history = append_timed_value(self._rpm_history, self._rpm)
            if result.connection_lost:
                self._set_connection_state(
                    "disconnected", error=result.error, reconnect_delay_s=reconnect_delay_s
                )
                return False
            self._set_connection_state("connected", error=result.error)
            return True

    def mark_connected(self, device: ObdDeviceSnapshot | None = None) -> None:
        """Record a finished connect, unless OBD was deselected meanwhile."""
        with self._lock:
            if self._selected:
                if device is not None:
                    self._device = device
                    self._helper_error = None
                self._cadence = ObdPollingCadence()
                self._set_connection_state("connected")

    def _mark_disconnected(self, error: str, reconnect_delay_s: float) -> None:
        with self._lock:
            if self._selected:
                self._set_connection_state(
                    "disconnected", error=error, reconnect_delay_s=reconnect_delay_s
                )

    def _set_connection_state(
        self,
        state: str,
        *,
        error: str | None = None,
        reconnect_delay_s: float = _INITIAL_RECONNECT_DELAY_S,
    ) -> None:
        self._connection_state = state
        self._device_connected = state == "connected"
        self._last_error = error
        self._reconnect_delay_s = reconnect_delay_s
