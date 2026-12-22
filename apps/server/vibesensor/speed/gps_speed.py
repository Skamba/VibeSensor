"""The GPS speed as gpsd reports it: the latest readings and the client that follows gpsd."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, replace

from vibesensor.common.json_types import JsonObject
from vibesensor.speed.gpsd_client import RECONNECT_DELAY_S, GpsdClient
from vibesensor.speed.gpsd_message_handler import (
    NO_FIX,
    GpsdReceivers,
    TpvReport,
    classify_gpsd_message,
)
from vibesensor.speed.timed_observation import TimedValue, append_timed_value, value_at

__all__ = ["GPSSpeedMonitor", "GpsState"]

GPSD_HOST = "127.0.0.1"
"""gpsd runs on the Pi itself (its port is ``gps.gpsd_port``)."""

_MAX_SPEED_MPS = 150.0
"""A reported speed above this (540 km/h) is a receiver glitch."""

_ZERO_CONFIRM_SAMPLES = 3
_ZERO_CONFIRM_FROM_MPS = 0.5
"""A drop to 0.0 from above this speed counts once the receiver repeats it: some
report a single 0.0 while driving."""


@dataclass(frozen=True, slots=True)
class GpsState:
    """What gpsd last told us, replaced whole so that other threads read it consistently."""

    connection_state: str
    speed: TimedValue | None = None
    speed_history: tuple[TimedValue, ...] = ()
    fix: TpvReport = NO_FIX
    """The last position report; its mode says whether the receiver had a fix."""
    device: str | None = None
    """The receiver gpsd reads (its device path); ``None`` while gpsd has none."""
    receivers: tuple[str, ...] = ()
    fix_wait_since_s: float | None = None
    """Since when a receiver is present without a fix; ``None`` with a fix or no receiver."""
    zero_speed_streak: int = 0
    last_error: str | None = None
    reconnect_delay_s: float = RECONNECT_DELAY_S


class GPSSpeedMonitor:
    """Track the GPS speed from gpsd's messages."""

    def __init__(self, gps_enabled: bool) -> None:
        self.enabled = gps_enabled
        self._state = GpsState("disconnected" if gps_enabled else "disabled")

    @property
    def state(self) -> GpsState:
        return self._state

    @property
    def speed_mps(self) -> float | None:
        speed = self._state.speed
        return None if speed is None else speed.value

    def speed_at(self, target_mono_s: float | None) -> float | None:
        """The speed measured around *target_mono_s*, if any."""
        return value_at(self._state.speed_history, target_mono_s)

    async def run(self, *, port: int, host: str = GPSD_HOST) -> None:
        if not self.enabled:
            await asyncio.Event().wait()  # the supervisor restarts a task that returns
        await GpsdClient(self, host=host, port=port).run()

    def mark_connected(self) -> None:
        self._state = replace(self._state, connection_state="connected", last_error=None)

    def mark_disconnected(self, *, error: str | None, reconnect_delay_s: float) -> None:
        """Forget the receiver and its speed; the history stays for windows that need it."""
        self._state = GpsState(
            "disconnected",
            speed_history=self._state.speed_history,
            last_error=error,
            reconnect_delay_s=reconnect_delay_s,
        )

    def handle_message(self, payload: JsonObject) -> bool:
        """Apply one gpsd message; return whether it was a TPV (position) report."""
        message = classify_gpsd_message(payload)
        if isinstance(message, GpsdReceivers):
            self._apply_receivers(message)
        elif message is not None:
            self._apply_tpv(message)
            return True
        return False

    def _apply_tpv(self, report: TpvReport) -> None:
        state = self._state
        now_s = time.monotonic()
        speed, history, zero_streak = state.speed, state.speed_history, 0
        if report.has_fix and report.speed is not None and 0 <= report.speed <= _MAX_SPEED_MPS:
            reading = TimedValue(report.speed, now_s)
            # The history the recording aligns to keeps every fix, a first 0.0 too:
            # only the live speed waits for a drop to zero to be confirmed, so a run
            # records a real stop from its first fix instead of a gap there.
            history = append_timed_value(history, reading)
            if reading.value == 0.0 and speed is not None and speed.value > _ZERO_CONFIRM_FROM_MPS:
                zero_streak = state.zero_speed_streak + 1
            if zero_streak == 0 or zero_streak >= _ZERO_CONFIRM_SAMPLES:
                speed = reading
        receivers = state.receivers
        if report.device is not None and report.device not in receivers:
            receivers = (*receivers, report.device)
        device = report.device or state.device
        self._state = replace(
            state,
            speed=speed,
            speed_history=history,
            zero_speed_streak=zero_streak,
            fix=report,
            receivers=receivers,
            device=device,
            fix_wait_since_s=_fix_wait_since(state, device=device, fix=report, now_s=now_s),
        )

    def _apply_receivers(self, message: GpsdReceivers) -> None:
        """Track which receivers gpsd has, from its DEVICES list or a DEVICE change."""
        state = self._state
        kept = () if message.replaces_all else state.receivers
        receivers = tuple(path for path in kept if path not in message.removed)
        receivers += tuple(path for path in message.added if path not in receivers)
        device = state.device
        if device not in receivers:
            device = receivers[0] if receivers else None
        # Once the receiver is unplugged, its last fix describes nothing.
        fix = NO_FIX if device is None else state.fix
        self._state = replace(
            state,
            receivers=receivers,
            device=device,
            fix=fix,
            fix_wait_since_s=_fix_wait_since(state, device=device, fix=fix, now_s=time.monotonic()),
        )


def _fix_wait_since(
    state: GpsState, *, device: str | None, fix: TpvReport, now_s: float
) -> float | None:
    """When the receiver started waiting for a fix: kept while it waits, cleared by a fix."""
    if device is None or fix.has_fix:
        return None
    return now_s if state.fix_wait_since_s is None else state.fix_wait_since_s
