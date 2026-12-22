"""One sensor's clock, seen from the server: its sync exchanges and which frames follow them.

A sensor stamps its frames on its own clock until it applies the offset a sync
command carries; from then on they are on the server's monotonic clock. The
server measures that offset from each acknowledged command and sends it with
the next one, so a sensor is synced after two round trips.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vibesensor.ingest.protocol_messages import AckMessage

__all__ = ["REBOOT_REWIND_US", "ClockEstimate", "SensorClockSync"]

# A sensor that reboots restarts its device clock; until the server's clock
# offset is re-applied (two sync round trips after the first DATA that shows the
# reboot) its t0_us is far behind the previous session. Genuine late/reordered
# UDP frames are only milliseconds behind, so a rewind this large means a new
# session.
REBOOT_REWIND_US = 2_000_000
# A sync exchange delayed on either side (a scheduling stall, a Wi-Fi retry) has an
# inflated round trip, and its offset estimate is off by up to half of it. Sensors
# apply each offset the server sends, so adopting such an estimate steps their
# t0_us by milliseconds. An exchange whose round trip is well above the one behind
# the current estimate is skipped, unless that estimate is getting old.
_RTT_OUTLIER_FACTOR = 2
_RTT_OUTLIER_MARGIN_US = 1_000
_OUTLIER_MAX_HOLD_US = 8_000_000
# Even an accepted exchange is off by up to half its round trip, and that error
# changes from one exchange to the next (Wi-Fi, scheduling on either side). Once a
# sensor stamps with an offset, a new estimate moves it by at most this much per
# exchange, so its t0_us never steps by more than the raw-capture timeline
# tolerance (0.75 sample, 234 us even at 3200 Hz) and FFT windows across a
# re-sync stay usable. 200 us per 2 s exchange tracks 100 ppm of crystal drift.
_MAX_SLEW_US = 200
# An offset that a new exchange proves wrong by more than this (beyond the half
# round trip that exchange can be off) is replaced outright: a few ms of absolute
# error does not matter to analysis, slewing out a large one would take minutes.
_STEP_MIN_ERROR_US = 5_000
# A clock-sync command still unacknowledged after this is presumed lost, so the
# next HELLO or DATA frame from a sensor that is not on the server clock starts
# another exchange. Round trips are milliseconds; a Wi-Fi retry stays well under.
_EXCHANGE_TIMEOUT_US = 500_000
# Frames the sensor queued before it applied the offset arrive in order, each
# continuing the one before it (the sensor holds up to 3 s of them,
# ``kDataMaxFrameAgeMs``). Only a run of lost frames puts a gap between them;
# past one this long the prediction is too loose and the frame counts as synced.
_MAX_HELD_BACK_FRAMES = 8
# A sensor's sample clock runs continuously: a frame on the same device timeline
# lands within this of where it predicts (sync offsets are ms to seconds).
_DEVICE_TIMELINE_MATCH_US = 5_000.0


@dataclass(frozen=True, slots=True)
class ClockEstimate:
    """The offset to send the sensor next (server minus device time) and its exchange."""

    offset_us: int
    round_trip_us: int
    measured_at_us: int
    """When its acknowledgement arrived, on the server's monotonic clock."""


@dataclass(frozen=True, slots=True)
class _PendingExchange:
    cmd_seq: int
    sent_us: int
    applies_offset: bool


@dataclass(frozen=True, slots=True)
class _Frame:
    """A DATA frame's place in time; ``receive_us`` is on the server's clock."""

    seq: int
    t0_us: int
    receive_us: int


@dataclass(slots=True)
class SensorClockSync:
    estimate: ClockEstimate | None = None
    offset_applied: bool = False
    """The sensor acknowledged a command that carried an offset to apply: from
    then on it stamps new frames on the server clock."""
    _pending: _PendingExchange | None = None
    _last_device_frame: _Frame | None = None
    """The latest frame stamped on bare device time (before the offset applied)."""

    def forget(self) -> None:
        """The sensor rebooted: its device clock restarted, its old offset no longer applies."""
        self.estimate = None
        self.offset_applied = False
        self._pending = None
        self._last_device_frame = None

    def exchange_sent(self, cmd_seq: int, *, sent_us: int, applies_offset: bool) -> None:
        self._pending = _PendingExchange(cmd_seq, sent_us, applies_offset)

    def exchange_due(self, now_us: int) -> bool:
        """Whether the sensor is not on the server clock and awaits a new exchange.

        One exchange runs at a time: a sensor streaming DATA (or saying HELLO)
        while its exchange is in flight starts no other until that one is
        acknowledged or presumed lost.
        """
        if self.offset_applied:
            return False
        return self._pending is None or now_us - self._pending.sent_us >= _EXCHANGE_TIMEOUT_US

    def awaits(self, cmd_seq: int) -> bool:
        return self._pending is not None and self._pending.cmd_seq == cmd_seq

    def acknowledge(self, ack: AckMessage, *, receive_us: int) -> bool:
        """End the pending exchange; return whether it shows that the sensor rebooted.

        A reboot also restarts this clock sync, from the offset just measured.
        """
        pending, self._pending = self._pending, None
        if pending is None:
            return False
        if pending.applies_offset:
            self.offset_applied = True
        if ack.device_receive_us is None or ack.device_send_us is None:
            return False
        processing_us = max(0, ack.device_send_us - ack.device_receive_us)
        round_trip_us = max(0, receive_us - pending.sent_us - processing_us)
        if self._is_round_trip_outlier(round_trip_us, receive_us):
            return False
        measured_us = (
            (pending.sent_us - ack.device_receive_us) + (receive_us - ack.device_send_us)
        ) // 2
        rebooted = self._stamps_with_previous_boot_offset(measured_us)
        if rebooted:
            self.forget()
        self.estimate = ClockEstimate(
            self._disciplined_offset(measured_us, round_trip_us), round_trip_us, receive_us
        )
        return rebooted

    def _is_round_trip_outlier(self, round_trip_us: int, receive_us: int) -> bool:
        current = self.estimate
        if current is None or receive_us - current.measured_at_us >= _OUTLIER_MAX_HOLD_US:
            return False
        return round_trip_us > max(
            _RTT_OUTLIER_FACTOR * current.round_trip_us,
            current.round_trip_us + _RTT_OUTLIER_MARGIN_US,
        )

    def _stamps_with_previous_boot_offset(self, measured_us: int) -> bool:
        """Whether the sensor rebooted and applied the offset of its previous boot.

        The server keeps a sensor's offset until it notices a reboot, and the
        sensor applies whatever offset the next sync carries, so a restarted
        sensor can stamp frames on its new device clock plus its previous boot's
        offset: seconds in the past. Those frames reveal the reboot only when
        they rewind more than ``REBOOT_REWIND_US`` behind the previous session,
        which a short previous session never does. That sync's acknowledgement
        already shows it: the measured offset grew by the time between the two
        boots, far more than crystal drift or a delayed exchange can move it.
        """
        return (
            self.offset_applied
            and self.estimate is not None
            and measured_us - self.estimate.offset_us > REBOOT_REWIND_US
        )

    def _disciplined_offset(self, measured_us: int, round_trip_us: int) -> int:
        """The offset to send next, given this exchange's measurement."""
        if self.estimate is None or not self.offset_applied:
            # Nothing stamps with an offset yet: take the measurement as is.
            return measured_us
        current_us = self.estimate.offset_us
        deviation_us = measured_us - current_us
        if abs(deviation_us) - round_trip_us // 2 > _STEP_MIN_ERROR_US:
            return measured_us
        return current_us + max(-_MAX_SLEW_US, min(_MAX_SLEW_US, deviation_us))

    def stamped_on_server_clock(
        self, *, seq: int, t0_us: int, receive_us: int, sample_count: int, sample_rate_hz: int
    ) -> bool:
        """Whether a DATA frame's ``t0_us`` is on the server clock.

        Frames stamped on the bare device clock cannot be aligned with other
        sensors. They can still arrive after the offset was acknowledged: the
        firmware stamps a frame when it queues it and sends the queue
        stop-and-wait.
        """
        frame = _Frame(seq, t0_us, receive_us)
        frame_us = sample_count * 1_000_000.0 / sample_rate_hz if sample_rate_hz > 0 else None
        on_device_time = self._continues_device_timeline(frame, frame_us)
        if on_device_time or (self._last_device_frame is None and not self.offset_applied):
            # Only frames on the device timeline extend it: a frame already stamped
            # on the server clock can arrive before the sync acknowledgement does.
            self._last_device_frame = frame
        return self.offset_applied and not on_device_time

    def _continues_device_timeline(self, frame: _Frame, frame_us: float | None) -> bool:
        """Whether *frame* continues the sensor's last frame stamped on bare device time.

        The t0 of a frame queued before the offset applied continues the device
        timeline (*frame_us* per sequence step), while frames stamped after it
        are the offset away from it. With an offset too small to tell, the two
        timelines coincide and the frame counts as synced.

        The first frame a server sees need not be on device time: a sensor that
        streams across a server restart keeps the offset it applied before it,
        and the next sync gives it about the same one. Such a frame starts no
        device timeline, or every later frame would continue it and never count
        as synced.
        """
        last = self._last_device_frame
        if last is None:
            return False
        offset_us = self.estimate.offset_us if self.estimate is not None else None
        if offset_us is not None and (
            abs(offset_us) <= _DEVICE_TIMELINE_MATCH_US
            or not _reads_as_device_time(last, offset_us)
        ):
            return False
        frames_after = (frame.seq - last.seq) & 0xFFFFFFFF
        if not 0 < frames_after <= _MAX_HELD_BACK_FRAMES:
            return False
        if frame_us is None:
            # Before its HELLO the frame duration that predicts the timeline is
            # unknown: the frame's own stamp tells which clock it is on.
            return offset_us is not None and _reads_as_device_time(frame, offset_us)
        predicted_t0_us = last.t0_us + frames_after * frame_us
        return abs(frame.t0_us - predicted_t0_us) <= _DEVICE_TIMELINE_MATCH_US


def _reads_as_device_time(frame: _Frame, offset_us: int) -> bool:
    """Whether *frame*'s stamp reads as bare device time rather than as the server clock.

    A frame on device time was received about ``offset_us`` after its stamp
    (plus the network and queue delay); one already on the server clock was
    received within that delay of it.
    """
    lag_us = frame.receive_us - frame.t0_us
    return abs(lag_us - offset_us) < abs(lag_us)
