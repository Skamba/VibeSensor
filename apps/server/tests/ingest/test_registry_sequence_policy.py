"""How the registry reads a sensor's sequence numbers: gaps, duplicates, late frames, restarts."""

from __future__ import annotations

import pytest
from test_support.runtime_lifecycle import build_registry_with_hello, make_data_message

from vibesensor.ingest.registry import DataUpdateResult, SensorRecord
from vibesensor.ingest.sensor_payloads import snapshot_for_api


class _Stream:
    """One sensor sending DATA frames to a registry that knows it."""

    def __init__(self) -> None:
        self.registry, self._sensor_id = build_registry_with_hello()

    def send(self, seq: int, t0_us: int, *, now_mono: float | None = None) -> DataUpdateResult:
        message = make_data_message(self._sensor_id, seq, t0_us)
        return self.registry.update_from_data(message, ("10.4.0.2", 50000), now_mono=now_mono)

    @property
    def record(self) -> SensorRecord:
        record = self.registry.get(self._sensor_id.hex())
        assert record is not None
        return record


@pytest.fixture
def stream() -> _Stream:
    return _Stream()


def test_a_sequence_gap_counts_the_frames_it_skips(stream: _Stream) -> None:
    stream.send(0, 10)
    stream.send(3, 20)

    row = snapshot_for_api(stream.registry)[0]
    assert row["frames_total"] == 2
    assert row["dropped_frames"] == 2
    assert row["mac_address"] == "aa:bb:cc:dd:ee:ff"


def test_resent_frames_are_duplicates_however_far_behind(stream: _Stream) -> None:
    for seq in (1, 2, 10):
        stream.send(seq, seq * 25_000)

    resent = [stream.send(seq, seq * 25_000) for seq in (1, 2)]

    assert all(result.is_duplicate and not result.reset_detected for result in resent)
    assert stream.record.duplicates_received == 2
    assert stream.record.frames_total == 3
    assert stream.record.last_t0_us == 250_000


def test_a_late_frame_does_not_rewind_the_live_state(stream: _Stream) -> None:
    for seq in (400, 402):
        stream.send(seq, 60_000_000 + seq * 10_000)

    late = stream.send(401, 60_000_000 + 401 * 10_000)

    assert late.is_late is True
    assert late.is_duplicate is False
    assert late.reset_detected is False
    record = stream.record
    assert (record.frames_total, record.frames_dropped, record.duplicates_received) == (2, 1, 0)
    assert (record.last_seq, record.last_t0_us) == (402, 60_000_000 + 402 * 10_000)


def test_rebooted_sensor_with_rewound_clock_starts_a_new_session(stream: _Stream) -> None:
    """A rebooted sensor restarts seq and device time; its frames must not be dropped as late."""
    # The previous session ran for a while: seq 400, t0 = 60 s (server-synced clock).
    stream.send(400, 60_000_000)

    # After a reboot seq restarts near 0 and t0 restarts on the unsynced device clock.
    first = stream.send(1, 250_000)
    second = stream.send(2, 500_000)

    assert (first.reset_detected, first.is_late, first.is_duplicate) == (True, False, False)
    assert (second.reset_detected, second.is_late, second.is_duplicate) == (False, False, False)
    assert (stream.record.last_seq, stream.record.last_t0_us) == (2, 500_000)


@pytest.mark.parametrize(
    "first_session_frames",
    [
        pytest.param(4, id="within-the-dedup-window"),
        pytest.param(200, id="beyond-the-dedup-window"),
    ],
)
def test_a_short_session_restarted_with_newer_times_has_no_duplicates(
    stream: _Stream, first_session_frames: int
) -> None:
    """The simulator run twice with the same sensor ids: under 1000 frames behind."""
    for seq in range(first_session_frames):
        stream.send(seq, seq * 10_000)
    results = [stream.send(seq, 3_000_000 + seq * 10_000) for seq in range(50)]

    assert not any(result.is_duplicate or result.is_late for result in results)
    assert stream.record.frames_total == first_session_frames + 50
    assert stream.record.duplicates_received == 0


def test_a_sequence_counter_wrapping_past_32_bits_is_one_unbroken_stream(stream: _Stream) -> None:
    def send(index: int) -> DataUpdateResult:
        return stream.send((0xFFFFFFFF - 199 + index) & 0xFFFFFFFF, index * 250_000)

    results = [send(index) for index in range(400)]
    resent = send(398)  # an unacknowledged frame sent again, 200 frames past the wrap

    assert not any(result.reset_detected for result in results)
    assert resent.is_duplicate
    assert stream.record.frames_total == 400
    assert stream.record.frames_dropped == 0


def test_a_restart_after_a_long_session_is_one_reset_not_one_per_frame(stream: _Stream) -> None:
    """Counter back by more than 1000 with a t0 that did not rewind: one new session.

    The restart flushes the live buffer and forgets the clock sync once; the new
    session's next frames continue it.
    """
    mono = 2.0
    for seq in range(2000):
        stream.send(seq, 10_000_000 + seq * 250_000, now_mono=mono)
        mono += 0.25
    # The sender restarts 30 s later; its fresh clock reads later than its last frame.
    mono += 30.0
    t0_us = 10_000_000 + 2000 * 250_000 + 5_000_000
    results = []
    for seq in range(20):
        results.append(stream.send(seq, t0_us + seq * 250_000, now_mono=mono))
        mono += 0.25

    assert [result.reset_detected for result in results] == [True] + [False] * 19
    assert not any(result.is_late or result.is_duplicate for result in results)
    assert stream.record.last_seq == 19
    assert stream.record.frames_dropped == 0
