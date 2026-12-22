"""Sensor registry — tracks active ESP32 sensors.

Maintains per-sensor state (sequence numbers, last-seen times, transport-error
counters), applies HELLO/DATA/ACK bookkeeping, decides which sensors are live or
stale, and lists raw sensor snapshots for transport presenters. A record's
``name`` is the runtime name (what the sensor advertises, or a default); the
name and location a user assigns are owned by ``settings.sensor_settings``.
"""

from __future__ import annotations

import copy
import math
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import RLock
from typing import TYPE_CHECKING, Literal

from vibesensor.common.recent_counter import RECENT_WINDOW_S, RecentCounter
from vibesensor.domain.sensor import normalize_sensor_id
from vibesensor.ingest.clock_sync import REBOOT_REWIND_US, SensorClockSync
from vibesensor.ingest.sensor_metadata import default_sensor_name, sanitize_sensor_name
from vibesensor.ingest.sensor_timing import SensorTimingGuard

if TYPE_CHECKING:
    from vibesensor.ingest.protocol_messages import AckMessage, DataMessage, HelloMessage

__all__ = [
    "DataUpdateResult",
    "ExpectedFrameLoss",
    "SensorRecord",
    "SensorRegistry",
    "SensorSnapshot",
    "firmware_control_port",
]

_DEDUP_WINDOW_SIZE = 128
_RESTART_SEQ_GAP = 1000
# A streaming sensor sends several frames a second and resends an unacknowledged
# one every 120 ms; one silent for longer stopped streaming (a Wi-Fi drop, whose
# last 3 s of frames it still delivers, or a reboot).
_STREAMING_SILENCE_MAX_S = 1.0
# Sequence numbers are 32-bit and wrap, so distances between them are counted
# modulo 2**32: less than half of it is "ahead", more is "behind".
_SEQ_MASK = 0xFFFFFFFF
_SEQ_HALF = 0x80000000
# Firmware listens for commands on this base port plus the last sensor-id (MAC)
# byte modulo 100 (``initialize_transport`` in firmware/esp/src/runtime_transport.cpp).
# tools/firmware/generate_protocol_contract_fixtures.py writes it to the firmware as
# ``VS_FIRMWARE_CONTROL_PORT_BASE`` (firmware/esp/include/vibesensor_contracts.h).
# Its HELLO announces the port; this predicts it for DATA that arrives first.
FIRMWARE_CONTROL_PORT_BASE = 9010

type ExpectedFrameLoss = Literal["stream_start", "bluetooth_scan", "bluetooth_pairing"]
"""Why frame loss is expected rather than a sensor or Wi-Fi fault.

- ``stream_start``: the sensor sends stop-and-wait and drops a frame it could
  not deliver within 3 s (``kDataMaxFrameAgeMs``). Frames it queued while the
  server was down (a restart or update) or before its handshake age out while
  the first ones are acknowledged, so its first seconds at this server show a
  gap of a few frames. A longer outage also overflows its send queue; its first
  HELLO here reports those drops.
- ``bluetooth_scan`` / ``bluetooth_pairing``: the Pi 3's Wi-Fi and Bluetooth
  share one radio; a Bluetooth scan or pairing starves Wi-Fi for its duration.
"""

STREAM_START_GRACE_S = 5.0
"""Gaps this soon after a sensor's stream started are its backlog draining."""
EXPECTED_LOSS_DRAIN_S = 3.0
"""An interruption's backlog keeps surfacing as gaps this long after it ends."""


@dataclass(slots=True)
class _DedupWindow:
    """The recently seen sequence numbers, within ``_DEDUP_WINDOW_SIZE`` of the newest."""

    _seen: set[int] = field(default_factory=set)
    _newest: int | None = None

    def clear(self) -> None:
        self._seen.clear()
        self._newest = None

    def track(self, seq: int) -> bool:
        """Return ``True`` when *seq* was seen before; otherwise remember it."""
        if seq in self._seen:
            return True
        self._seen.add(seq)
        if self._newest is None or ((seq - self._newest) & _SEQ_MASK) < _SEQ_HALF:
            self._newest = seq
        if len(self._seen) > _DEDUP_WINDOW_SIZE:
            newest = self._newest
            self._seen = {s for s in self._seen if ((newest - s) & _SEQ_MASK) < _DEDUP_WINDOW_SIZE}
        return False


@dataclass(slots=True)
class DataUpdateResult:
    """What one DATA message meant for its sensor's record."""

    reset_detected: bool = False
    is_duplicate: bool = False
    is_late: bool = False
    # Whether the frame's t0_us is on the server clock: the sensor has applied a
    # synced clock offset and this frame was stamped with it. Frames stamped on
    # the bare device clock (before the first applied sync) are not alignable.
    clock_synced: bool = False
    # Whether the control plane should start a clock-sync exchange with the sensor
    # now: it is not on the server clock and no exchange is in flight.
    sync_due: bool = False


@dataclass(slots=True)
class SensorRecord:
    """Everything the server knows about one sensor since it first heard it."""

    sensor_id: str
    name: str
    firmware_version: str = ""
    sample_rate_hz: int = 0
    frame_samples: int = 0
    # When the sensor was last heard; 0 until its first message.
    last_seen_mono: float = 0.0
    # When a parse error or server queue drop was last counted for it: such a
    # datagram does not make a sensor live, but it keeps its record retained.
    last_error_mono: float = 0.0
    control_addr: tuple[str, int] | None = None
    frames_total: int = 0
    frames_dropped: int = 0
    # Frames the sensor's send queue dropped, summed from the increments of its
    # own counter (HELLO ``queue_overflow_drops``); never resets, like
    # ``frames_dropped``. The sensor's counter itself restarts when it reboots.
    queue_overflow_drops: int = 0
    # The sensor's counter in its latest HELLO; ``None`` until its first HELLO
    # at this server.
    reported_queue_overflow_drops: int | None = None
    server_queue_drops: int = 0
    parse_errors: int = 0
    # The newest accepted frame; both ``None`` until the first of a session.
    last_seq: int | None = None
    last_t0_us: int | None = None
    # A reboot that a sync acknowledgement revealed (``SensorClockSync.acknowledge``)
    # before any frame of the new boot: the next accepted frame reports it as
    # ``reset_detected``, so ingest flushes the previous boot's samples.
    reboot_pending: bool = False
    clock: SensorClockSync = field(default_factory=SensorClockSync)
    timing_guard: SensorTimingGuard = field(default_factory=SensorTimingGuard)
    duplicates_received: int = 0
    dedup_window: _DedupWindow = field(default_factory=_DedupWindow)
    # Last-minute counts behind the live and health warnings; the totals above
    # never reset and stay for diagnostics.
    recent_frames: RecentCounter = field(default_factory=RecentCounter)
    recent_frames_dropped: RecentCounter = field(default_factory=RecentCounter)
    # Frames lost to an expected interruption (``ExpectedFrameLoss``): part of
    # ``frames_dropped`` (``queue_overflow_drops``) but kept out of the recent
    # loss warnings, capture readiness and a run's loss counts.
    expected_frames_dropped: int = 0
    recent_expected_frames_dropped: RecentCounter = field(default_factory=RecentCounter)
    expected_queue_overflow_drops: int = 0
    last_expected_loss_reason: ExpectedFrameLoss | None = None
    # When the sensor's current stream started at this server (its first frame
    # after the server started, the sensor connected, or the sensor rebooted).
    stream_start_mono: float | None = None
    recent_queue_overflow_drops: RecentCounter = field(default_factory=RecentCounter)
    recent_server_queue_drops: RecentCounter = field(default_factory=RecentCounter)
    recent_parse_errors: RecentCounter = field(default_factory=RecentCounter)


@dataclass(slots=True)
class SensorSnapshot:
    """Raw sensor snapshot assembled from registry runtime state."""

    sensor_id: str
    name: str
    connected: bool
    firmware_version: str = ""
    sample_rate_hz: int = 0
    frame_samples: int = 0
    last_seen_age_ms: int | None = None
    frames_total: int = 0
    dropped_frames: int = 0
    frame_loss_recent: bool = False


FRAME_LOSS_WARN_RATIO = 0.01
"""Share of a sensor's frames lost in the recent window that raises a warning.

Wi-Fi drops an occasional UDP datagram; a sensor that lost one frame an hour
ago is healthy now.
"""


def recent_frame_loss(record: SensorRecord, now_mono: float) -> bool:
    """Whether *record* lost at least ``FRAME_LOSS_WARN_RATIO`` of its recent frames."""
    dropped = record.recent_frames_dropped.total(now_mono)
    if dropped == 0:
        return False
    received = record.recent_frames.total(now_mono)
    return dropped >= FRAME_LOSS_WARN_RATIO * (dropped + received)


def firmware_control_port(sensor_id: str) -> int:
    """The control port the firmware binds for *sensor_id* (a normalized MAC hex)."""
    return FIRMWARE_CONTROL_PORT_BASE + int(sensor_id[-2:], 16) % 100


def _apply_data_message(
    record: SensorRecord,
    msg: DataMessage,
    *,
    mono: float,
    expected_loss: ExpectedFrameLoss | None,
) -> DataUpdateResult:
    """Apply one DATA message to its sensor's record.

    A sequence gap counts toward ``frames_dropped``; it raises the recent loss
    warnings unless *expected_loss* names an interruption in progress or the
    sensor's stream only just started.
    """
    seq, t0_us = msg.seq, msg.t0_us
    record.last_seen_mono = mono

    rebooted = is_late = False
    if record.last_seq is not None and record.last_t0_us is not None:
        behind = (record.last_seq - seq) & _SEQ_MASK
        if t0_us > record.last_t0_us:
            if behind < _RESTART_SEQ_GAP:
                # A restarted short-lived sender reuses low sequence numbers with a
                # newer t0_us: neither duplicates nor late frames.
                _restart_numbering(record)
        elif 0 < behind < _SEQ_HALF:
            # A frame rewound this far is the first of a new session, not one more
            # "late" frame until the sensor's clock catches up.
            rebooted = t0_us < record.last_t0_us - REBOOT_REWIND_US
            is_late = not rebooted
    if rebooted:
        _restart_session(record)

    clock_synced = record.clock.stamped_on_server_clock(
        seq=seq,
        t0_us=t0_us,
        receive_us=int(mono * 1_000_000),
        sample_count=msg.sample_count,
        sample_rate_hz=record.sample_rate_hz,
    )
    if record.dedup_window.track(seq):
        record.duplicates_received += 1
        return DataUpdateResult(is_duplicate=True, clock_synced=clock_synced)
    if is_late:
        return DataUpdateResult(is_late=True, clock_synced=clock_synced)

    record.frames_total += 1
    record.recent_frames.add(1, mono)
    reset_detected = rebooted or record.reboot_pending
    record.reboot_pending = False
    missed_frames = 0
    if record.last_seq is None:
        record.stream_start_mono = mono
    elif _RESTART_SEQ_GAP < ((record.last_seq - seq) & _SEQ_MASK) < _SEQ_HALF:
        # Far behind with a newer t0_us: the sensor restarted.
        _restart_session(record)
        record.dedup_window.track(seq)
        record.stream_start_mono = mono
        clock_synced = False
        reset_detected = True
    else:
        gap = (seq - record.last_seq - 1) & _SEQ_MASK
        if 0 < gap < _SEQ_HALF:
            _count_dropped_frames(record, gap, mono=mono, expected_loss=expected_loss)
            missed_frames = gap

    # Every accepted frame is the newest: one behind it is a duplicate, late, or
    # starts a new session, whose numbering starts here. Left on the old
    # session's number, every later frame would read as another restart.
    record.last_seq = seq
    record.last_t0_us = t0_us
    if clock_synced:
        record.timing_guard.observe(
            t0_us=t0_us,
            sample_count=msg.sample_count,
            sample_rate_hz=record.sample_rate_hz,
            receive_mono_s=mono,
            missed_frames=missed_frames,
        )
    return DataUpdateResult(reset_detected=reset_detected, clock_synced=clock_synced)


def _restart_numbering(record: SensorRecord) -> None:
    record.last_seq = None
    record.last_t0_us = None
    record.dedup_window.clear()
    record.timing_guard.reset()


def _restart_session(record: SensorRecord) -> None:
    """Start a rebooted sensor's new session: new sequence numbers, a new device clock."""
    _restart_numbering(record)
    record.clock.forget()


def _count_dropped_frames(
    record: SensorRecord,
    gap: int,
    *,
    mono: float,
    expected_loss: ExpectedFrameLoss | None,
) -> None:
    record.frames_dropped += gap
    expected_loss = expected_loss or _stream_start_loss(record, mono)
    if expected_loss is None:
        record.recent_frames_dropped.add(gap, mono)
        return
    record.expected_frames_dropped += gap
    record.recent_expected_frames_dropped.add(gap, mono)
    record.last_expected_loss_reason = expected_loss


def _count_queue_overflow_drops(
    record: SensorRecord,
    reported: int,
    *,
    mono: float,
    expected_loss: ExpectedFrameLoss | None,
) -> None:
    """Count the increase of the sensor's queue-overflow counter since its last HELLO.

    The first HELLO at this server carries everything the sensor dropped before
    the server knew it: the frames it queued while the server was down (a
    restart or update) overflow its queue. That, and drops reported while its
    stream is starting, is ``stream_start`` loss, in no run.
    """
    previous = record.reported_queue_overflow_drops
    record.reported_queue_overflow_drops = reported
    # The sensor's counter restarts from zero when it reboots.
    new_drops = reported if previous is None or reported < previous else reported - previous
    if new_drops <= 0:
        return
    record.queue_overflow_drops += new_drops
    if previous is None:
        expected_loss = "stream_start"
    expected_loss = expected_loss or _stream_start_loss(record, mono)
    if expected_loss is None:
        record.recent_queue_overflow_drops.add(new_drops, mono)
        return
    record.expected_queue_overflow_drops += new_drops
    record.last_expected_loss_reason = expected_loss


def _stream_start_loss(record: SensorRecord, mono: float) -> ExpectedFrameLoss | None:
    start = record.stream_start_mono
    return "stream_start" if start is not None and mono - start < STREAM_START_GRACE_S else None


class SensorRegistry:
    """Thread-safe registry of live and recently-retained ESP32 sensors.

    Its methods take *now_mono* on the monotonic clock (default: now): the Pi has
    no RTC, so its wall clock can step by hours (NTP, or a browser setting it)
    between two frames.
    """

    def __init__(
        self,
        live_ttl_seconds: float = 10.0,
        retention_ttl_seconds: float = 120.0,
    ):
        self._lock = RLock()
        self._live_ttl_s = max(1.0, live_ttl_seconds)
        self._retention_ttl_s = max(self._live_ttl_s, retention_ttl_seconds)
        self._sensors: dict[str, SensorRecord] = {}
        self._expected_loss: ExpectedFrameLoss | None = None
        self._expected_loss_until_mono = 0.0

    def _get_or_create(self, sensor_id: str) -> SensorRecord:
        normalized = normalize_sensor_id(sensor_id)
        record = self._sensors.get(normalized)
        if record is None:
            record = SensorRecord(sensor_id=normalized, name=default_sensor_name(normalized))
            self._sensors[normalized] = record
        return record

    def _is_live(self, record: SensorRecord, mono: float) -> bool:
        return record.last_seen_mono > 0 and mono - record.last_seen_mono <= self._live_ttl_s

    def update_from_hello(
        self, hello: HelloMessage, addr: tuple[str, int], *, now_mono: float | None = None
    ) -> bool:
        """Record a HELLO; return whether the sensor needs a clock-sync exchange now.

        A sensor that is not stamping on the server clock yet (it just connected or
        rebooted) and has no exchange in flight is synced right away instead of at
        the next periodic broadcast, so it streams few chunks raw capture must drop.
        So is a sensor that was silent for longer than a streaming one ever is: it
        may have rebooted unnoticed, and the exchange shows a restarted clock (see
        ``SensorClockSync.acknowledge``) before its first frame. The announced
        control port replaces one predicted from DATA.
        """
        with self._lock:
            mono = time.monotonic() if now_mono is None else now_mono
            record = self._get_or_create(hello.sensor_id.hex())
            was_silent = (
                record.last_seen_mono > 0.0
                and mono - record.last_seen_mono > _STREAMING_SILENCE_MAX_S
            )
            record.last_seen_mono = mono
            record.control_addr = (addr[0], hello.control_port or addr[1])
            record.sample_rate_hz = hello.sample_rate_hz
            record.frame_samples = hello.frame_samples
            if record.firmware_version and hello.firmware_version != record.firmware_version:
                record.dedup_window.clear()
            record.firmware_version = hello.firmware_version
            _count_queue_overflow_drops(
                record,
                hello.queue_overflow_drops,
                mono=mono,
                expected_loss=self._active_expected_loss(mono),
            )
            record.name = sanitize_sensor_name(hello.name) or record.name
            # An exchange still pending with a silent sensor was lost with it.
            return was_silent or record.clock.exchange_due(int(mono * 1_000_000))

    def update_from_data(
        self, data_msg: DataMessage, addr: tuple[str, int], *, now_mono: float | None = None
    ) -> DataUpdateResult:
        """Update bookkeeping from a DATA message.

        Duplicates are tracked but do not inflate counters or timing metrics.

        DATA can arrive before a sensor's first HELLO (sensors keep streaming
        across a server restart and say HELLO only every 2 s) and reveals a
        sensor reboot; either way an unsynced sensor is flagged ``sync_due`` so
        it is synced at once instead of losing up to its next HELLO of raw capture.
        Until a HELLO announces the control port, the firmware's is predicted.
        """
        with self._lock:
            mono = time.monotonic() if now_mono is None else now_mono
            record = self._get_or_create(data_msg.sensor_id.hex())
            if record.control_addr is None:
                record.control_addr = (addr[0], firmware_control_port(record.sensor_id))
            result = _apply_data_message(
                record, data_msg, mono=mono, expected_loss=self._active_expected_loss(mono)
            )
            result.sync_due = record.clock.exchange_due(int(mono * 1_000_000))
            return result

    def update_from_ack(self, ack: AckMessage, *, now_mono: float | None = None) -> bool:
        """Record an ACK; return whether a measured offset now awaits its applying exchange.

        The first exchange with a sensor only measures the offset; sending the
        exchange that carries it at once, rather than at the next broadcast, puts
        the sensor on the server clock within two round trips of connecting.
        """
        with self._lock:
            mono = time.monotonic() if now_mono is None else now_mono
            record = self._get_or_create(ack.sensor_id.hex())
            record.last_seen_mono = mono
            clock = record.clock
            if not clock.awaits(ack.cmd_seq):
                return False
            if clock.acknowledge(ack, receive_us=int(mono * 1_000_000)):
                _restart_numbering(record)
                record.reboot_pending = True
            return not clock.offset_applied and clock.estimate is not None

    def mark_sync_sent(
        self,
        sensor_id: str,
        cmd_seq: int,
        *,
        sync_send_us: int,
        sync_applies_offset: bool = False,
    ) -> None:
        """Track a sent clock-sync command so the sensor's ACK can be matched to it."""
        with self._lock:
            self._get_or_create(sensor_id).clock.exchange_sent(
                cmd_seq, sent_us=sync_send_us, applies_offset=sync_applies_offset
            )

    @contextmanager
    def expecting_frame_loss(self, reason: ExpectedFrameLoss) -> Iterator[None]:
        """Attribute frame loss to *reason* while the block runs and briefly after."""
        with self._lock:
            self._expected_loss = reason
            self._expected_loss_until_mono = math.inf
        try:
            yield
        finally:
            with self._lock:
                self._expected_loss_until_mono = time.monotonic() + EXPECTED_LOSS_DRAIN_S

    def _active_expected_loss(self, mono: float) -> ExpectedFrameLoss | None:
        return self._expected_loss if mono <= self._expected_loss_until_mono else None

    def note_parse_error(self, sensor_id: str | None) -> None:
        """Count a malformed datagram for the sensor it names (``None``: it names none)."""
        if sensor_id is None:
            return
        with self._lock:
            record = self._get_or_create(sensor_id)
            record.last_error_mono = time.monotonic()
            record.parse_errors += 1
            record.recent_parse_errors.add(1, record.last_error_mono)

    def note_server_queue_drop(self, sensor_id: str | None) -> None:
        """Count a datagram dropped at the full ingest queue, like a parse error."""
        if sensor_id is None:
            return
        with self._lock:
            record = self._get_or_create(sensor_id)
            record.last_error_mono = time.monotonic()
            record.server_queue_drops += 1
            record.recent_server_queue_drops.add(1, record.last_error_mono)

    def remove_sensor(self, sensor_id: str) -> bool:
        try:
            normalized = normalize_sensor_id(sensor_id)
        except ValueError:
            return False
        with self._lock:
            return self._sensors.pop(normalized, None) is not None

    def get(self, sensor_id: str) -> SensorRecord | None:
        """Return a point-in-time copy of *sensor_id*'s record.

        Its fields no longer change, but its clock, timing guard and recent
        counters are the live ones.
        """
        try:
            normalized = normalize_sensor_id(sensor_id)
        except ValueError:
            return None
        with self._lock:
            record = self._sensors.get(normalized)
            return copy.copy(record) if record is not None else None

    def active_sensor_ids(self, *, now_mono: float | None = None) -> list[str]:
        with self._lock:
            mono = time.monotonic() if now_mono is None else now_mono
            return [
                record.sensor_id for record in self._sensors.values() if self._is_live(record, mono)
            ]

    def evict_stale(self, *, now_mono: float | None = None) -> list[str]:
        """Forget the sensors not heard for the retention time; return their ids."""
        with self._lock:
            mono = time.monotonic() if now_mono is None else now_mono
            stale_ids = [
                sensor_id
                for sensor_id, record in self._sensors.items()
                if mono - max(record.last_seen_mono, record.last_error_mono) > self._retention_ttl_s
            ]
            for sensor_id in stale_ids:
                del self._sensors[sensor_id]
            return stale_ids

    def sensor_snapshots(self, *, now_mono: float | None = None) -> list[SensorSnapshot]:
        """Return raw per-sensor snapshots for transport presenters, ordered by sensor id."""
        with self._lock:
            mono = time.monotonic() if now_mono is None else now_mono
            return [
                SensorSnapshot(
                    sensor_id=record.sensor_id,
                    name=record.name,
                    connected=self._is_live(record, mono),
                    firmware_version=record.firmware_version,
                    sample_rate_hz=record.sample_rate_hz,
                    frame_samples=record.frame_samples,
                    last_seen_age_ms=(
                        round(max(0.0, mono - record.last_seen_mono) * 1000)
                        if record.last_seen_mono
                        else None
                    ),
                    frames_total=record.frames_total,
                    dropped_frames=record.frames_dropped,
                    frame_loss_recent=recent_frame_loss(record, mono),
                )
                for _sensor_id, record in sorted(self._sensors.items())
            ]

    def recent_data_loss_snapshot(self, *, now_mono: float | None = None) -> dict[str, int]:
        """Data loss in the last ``RECENT_WINDOW_S`` seconds, summed over sensors.

        ``frame_loss_sensors`` counts sensors over ``FRAME_LOSS_WARN_RATIO``.
        ``expected_frames_dropped`` (an expected interruption) is not in
        ``frames_dropped``.
        """
        with self._lock:
            mono = time.monotonic() if now_mono is None else now_mono
            records = self._sensors.values()
            return {
                "window_s": int(RECENT_WINDOW_S),
                "frame_loss_sensors": sum(recent_frame_loss(r, mono) for r in records),
                "frames_dropped": sum(r.recent_frames_dropped.total(mono) for r in records),
                "expected_frames_dropped": sum(
                    r.recent_expected_frames_dropped.total(mono) for r in records
                ),
                "queue_overflow_drops": sum(
                    r.recent_queue_overflow_drops.total(mono) for r in records
                ),
                "server_queue_drops": sum(r.recent_server_queue_drops.total(mono) for r in records),
                "parse_errors": sum(r.recent_parse_errors.total(mono) for r in records),
            }

    def data_loss_snapshot(self) -> dict[str, int]:
        """Data loss since the server started, summed over the sensors it still tracks."""
        with self._lock:
            records = self._sensors.values()
            return {
                "tracked_sensors": len(records),
                "affected_sensors": sum(
                    any(
                        (
                            r.frames_dropped,
                            r.queue_overflow_drops,
                            r.server_queue_drops,
                            r.parse_errors,
                        )
                    )
                    for r in records
                ),
                "frames_dropped": sum(r.frames_dropped for r in records),
                "queue_overflow_drops": sum(r.queue_overflow_drops for r in records),
                "server_queue_drops": sum(r.server_queue_drops for r in records),
                "parse_errors": sum(r.parse_errors for r in records),
            }
