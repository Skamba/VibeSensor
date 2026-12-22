"""The live processing loop: clock sync, spectra, eviction, and failure backoff."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING

import anyio

from vibesensor.common.exceptions import ProcessingError
from vibesensor.common.failure_utils import bounded_failure_message

if TYPE_CHECKING:
    from vibesensor.ingest.diagnostics import IngestDiagnosticsCollector
    from vibesensor.ingest.registry import SensorRegistry
    from vibesensor.ingest.udp_control_tx import UDPControlPlane
    from vibesensor.live.processor import SignalProcessor

__all__ = [
    "CLOCK_SYNC_INTERVAL_S",
    "MAX_CONSECUTIVE_FAILURES",
    "MAX_FATAL_BACKOFF_CYCLES",
    "STALE_DATA_AGE_S",
    "ProcessingFailureCategory",
    "ProcessingHealth",
    "ProcessingLoop",
    "ProcessingLoopFailure",
    "ProcessingLoopState",
    "ProcessingTickFailure",
]

LOGGER = logging.getLogger(__name__)

STALE_DATA_AGE_S = 2.0
"""Sensors without fresh UDP data within this window are excluded from spectrum output."""

MAX_CONSECUTIVE_FAILURES = 25
"""After this many consecutive processing failures, enter fatal backoff."""

FAILURE_BACKOFF_S = 5
"""Seconds to sleep on fatal failure threshold before retrying the loop."""

MAX_FATAL_BACKOFF_CYCLES = 3
"""After this many fatal backoff cycles, escalate to a managed task failure."""

_MAX_FAILURE_MESSAGE_LEN = 240
_MAX_RETRY_DELAY_S = 5.0
_MAX_BACKOFF_EXPONENT = 6

_OPERATIONAL_PROCESSING_EXCEPTIONS = (OSError, ProcessingError)
# With few sensors the loop ticks faster than ``fft_update_hz``, while it computes
# for at most half the time.
_LOW_LOAD_SENSOR_LIMIT = 8
_LOW_LOAD_UPDATE_HZ = 10
_LOW_LOAD_MAX_DUTY_CYCLE = 0.5

CLOCK_SYNC_INTERVAL_S = 2.0
"""Seconds between ``CMD_SYNC_CLOCK`` broadcasts, on the monotonic clock.

A sensor that connects is synced at its HELLO (``UDPControlPlane`` runs both
exchanges at once); the broadcast refreshes the offset and catches a sensor
whose HELLO exchange was lost. The interval stays well inside the
registry's 8 s slow-exchange hold and the 15 s raw-capture sync-age limit, so a
few lost or rejected exchanges in a row neither keep a slow estimate nor make
the finalize proof ``stale_sync``. Timed rather than counted in ticks, so the
low-load fast path, sensor count and CPU load don't change it.
"""


class ProcessingHealth(StrEnum):
    """Health status of the processing loop."""

    OK = "ok"
    DEGRADED = "degraded"
    FATAL = "fatal"


@dataclass(slots=True)
class ProcessingLoopState:
    """Health and timing of the processing loop, read by health reporting."""

    processing_state: ProcessingHealth = ProcessingHealth.OK
    processing_failure_count: int = 0
    processing_failure_categories: dict[str, int] = field(default_factory=dict)
    last_failure_category: str | None = None
    last_failure_message: str | None = None
    sample_rate_mismatch_logged: set[str] = field(default_factory=set)
    frame_size_mismatch_logged: set[str] = field(default_factory=set)
    last_tick_duration_s: float = 0.0
    max_tick_duration_s: float = 0.0
    tick_count: int = 0


class ProcessingFailureCategory(StrEnum):
    """Stable categories for operational processing-tick failures."""

    SYNC_CLOCK = "sync_clock"
    COMPUTE_ALL = "compute_all"
    EVICT_SENSORS = "evict_sensors"


class ProcessingTickFailure(ProcessingError):
    """A tick failed for an operational reason; the loop retries it."""

    def __init__(self, category: ProcessingFailureCategory, cause: Exception) -> None:
        super().__init__(str(cause))
        self.category = category
        self.cause = cause


class ProcessingLoopFailure(RuntimeError):
    """The loop stayed unhealthy through its backoffs; the task supervisor takes over."""

    def __init__(self, failure: ProcessingTickFailure) -> None:
        super().__init__(
            "Processing loop remained unhealthy after "
            f"{MAX_FATAL_BACKOFF_CYCLES} fatal backoff cycles "
            f"({failure.category.value}): {bounded_failure_message(failure.cause)}"
        )


class ProcessingLoop:
    """Computes the live spectra at a steady rate, with backoff when ticks keep failing."""

    def __init__(
        self,
        *,
        state: ProcessingLoopState,
        fft_update_hz: int,
        sample_rate_hz: int,
        fft_n: int,
        registry: SensorRegistry,
        processor: SignalProcessor,
        control_plane: UDPControlPlane | None = None,
        ingest_diagnostics: IngestDiagnosticsCollector | None = None,
    ) -> None:
        self.state = state
        self._interval_s = 1.0 / max(1, fft_update_hz)
        self._sample_rate_hz = sample_rate_hz
        self._fft_n = fft_n
        self._registry = registry
        self._processor = processor
        self._control_plane = control_plane
        self._ingest_diagnostics = ingest_diagnostics
        self._consecutive_failures = 0
        self._fatal_backoff_cycles = 0

    async def run(self) -> None:
        """Tick until cancelled, or until failures outlast the backoff cycles."""
        next_sync_clock_s = time.monotonic() + CLOCK_SYNC_INTERVAL_S
        while True:
            tick_start = time.monotonic()
            sync_clock = tick_start >= next_sync_clock_s
            if sync_clock:
                next_sync_clock_s += CLOCK_SYNC_INTERVAL_S
                if next_sync_clock_s <= tick_start:  # after a stall: no burst
                    next_sync_clock_s = tick_start + CLOCK_SYNC_INTERVAL_S
            try:
                sensor_count = await self.run_tick(sync_clock=sync_clock)
            except ProcessingTickFailure as failure:
                delay_s = await self._handle_failure(failure)
            else:
                delay_s = self._handle_success(time.monotonic() - tick_start, sensor_count)
            await anyio.sleep(delay_s)

    # -- one tick --------------------------------------------------------------

    async def run_tick(self, *, sync_clock: bool) -> int:
        """Sync clocks if due, compute every fresh sensor, evict; return how many computed."""
        if sync_clock:
            self._sync_clock()
        sample_rates = self._fresh_sensor_sample_rates()
        compute_failure: ProcessingTickFailure | None = None
        try:
            await anyio.to_thread.run_sync(
                partial(
                    self._processor.compute_all,
                    list(sample_rates),
                    sample_rates_hz=sample_rates,
                )
            )
        except _OPERATIONAL_PROCESSING_EXCEPTIONS as exc:
            compute_failure = ProcessingTickFailure(ProcessingFailureCategory.COMPUTE_ALL, exc)
        # Evict even after a failed compute, or buffers of gone sensors pile up.
        try:
            self._processor.evict_sensors(set(self._registry.active_sensor_ids()))
        except _OPERATIONAL_PROCESSING_EXCEPTIONS as exc:
            if compute_failure is None:
                raise ProcessingTickFailure(ProcessingFailureCategory.EVICT_SENSORS, exc) from exc
            LOGGER.warning("Evicting sensors failed too after compute_all failed.", exc_info=True)
        if compute_failure is not None:
            raise compute_failure from compute_failure.cause
        return len(sample_rates)

    def _sync_clock(self) -> None:
        if self._control_plane is None:
            return
        try:
            # On the event loop, like every other send on the control transport:
            # asyncio transports are not thread-safe, and the sensor's ACK, handled
            # on the loop, must find the exchange already recorded as pending. A few
            # non-blocking UDP sends are cheap.
            self._control_plane.broadcast_sync_clock()
        except OSError as exc:
            raise ProcessingTickFailure(ProcessingFailureCategory.SYNC_CLOCK, exc) from exc

    def _fresh_sensor_sample_rates(self) -> dict[str, int]:
        """The declared sample rate of every sensor with recent data."""
        evicted_ids = self._registry.evict_stale()
        if self._ingest_diagnostics is not None and evicted_ids:
            self._ingest_diagnostics.forget_sensors(evicted_ids)
        fresh_ids = self._processor.sensors_with_recent_data(
            self._registry.active_sensor_ids(),
            max_age_s=STALE_DATA_AGE_S,
        )
        sample_rates: dict[str, int] = {}
        for sensor_id in fresh_ids:
            record = self._registry.get(sensor_id)
            if record is None:
                continue
            sample_rates[sensor_id] = record.sample_rate_hz
            self._log_mismatches_once(sensor_id, record.sample_rate_hz, record.frame_samples)
        return sample_rates

    def _log_mismatches_once(self, sensor_id: str, rate_hz: int, frame_samples: int) -> None:
        # Both are 0 until the sensor's HELLO.
        rates_logged = self.state.sample_rate_mismatch_logged
        if rate_hz > 0 and rate_hz != self._sample_rate_hz and sensor_id not in rates_logged:
            rates_logged.add(sensor_id)
            LOGGER.warning(
                "Sensor %s uses sample_rate_hz=%d; default config is %d.",
                sensor_id,
                rate_hz,
                self._sample_rate_hz,
            )
        sizes_logged = self.state.frame_size_mismatch_logged
        if frame_samples > self._fft_n and sensor_id not in sizes_logged:
            sizes_logged.add(sensor_id)
            LOGGER.error(
                "Sensor %s reported frame_samples=%d larger than fft_n=%d; ingest may be degraded.",
                sensor_id,
                frame_samples,
                self._fft_n,
            )

    # -- outcome of a tick -----------------------------------------------------

    def _handle_success(self, tick_duration_s: float, sensor_count: int) -> float:
        """Record a good tick; return the delay before the next one."""
        self._consecutive_failures = 0
        self._fatal_backoff_cycles = 0
        state = self.state
        state.last_tick_duration_s = tick_duration_s
        state.max_tick_duration_s = max(state.max_tick_duration_s, tick_duration_s)
        state.tick_count += 1
        state.processing_state = ProcessingHealth.OK
        if not 0 < sensor_count <= _LOW_LOAD_SENSOR_LIMIT:
            return self._interval_s
        period_s = max(1.0 / _LOW_LOAD_UPDATE_HZ, tick_duration_s / _LOW_LOAD_MAX_DUTY_CYCLE)
        return max(0.0, period_s - tick_duration_s)

    async def _handle_failure(self, failure: ProcessingTickFailure) -> float:
        """Record a failed tick; return the retry delay, back off, or escalate."""
        category = failure.category.value
        LOGGER.warning(
            "Processing loop tick failed in %s; will retry.", category, exc_info=failure.cause
        )
        state = self.state
        state.processing_failure_count += 1
        state.last_failure_category = category
        state.last_failure_message = bounded_failure_message(
            failure.cause, max_length=_MAX_FAILURE_MESSAGE_LEN
        )
        state.processing_failure_categories[category] = (
            state.processing_failure_categories.get(category, 0) + 1
        )
        self._consecutive_failures += 1
        if self._consecutive_failures < MAX_CONSECUTIVE_FAILURES:
            state.processing_state = ProcessingHealth.DEGRADED
            exponent = min(_MAX_BACKOFF_EXPONENT, self._consecutive_failures)
            return min(_MAX_RETRY_DELAY_S, self._interval_s * 2.0**exponent)

        state.processing_state = ProcessingHealth.FATAL
        self._consecutive_failures = 0
        self._fatal_backoff_cycles += 1
        LOGGER.error(
            "Processing loop hit %d consecutive failures (fatal cycle %d/%d, %d failures in all).",
            MAX_CONSECUTIVE_FAILURES,
            self._fatal_backoff_cycles,
            MAX_FATAL_BACKOFF_CYCLES,
            state.processing_failure_count,
        )
        if self._fatal_backoff_cycles >= MAX_FATAL_BACKOFF_CYCLES:
            raise ProcessingLoopFailure(failure)
        await anyio.sleep(FAILURE_BACKOFF_S)
        state.processing_state = ProcessingHealth.DEGRADED
        return self._interval_s
