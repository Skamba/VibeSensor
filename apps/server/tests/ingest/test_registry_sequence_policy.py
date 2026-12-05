"""Registry sequence/deduplication behavior contracts."""

from __future__ import annotations

import numpy as np
from test_support.runtime_lifecycle import (
    build_registry_with_hello as _make_registry_with_hello,
)
from test_support.runtime_lifecycle import make_data_message as _data_msg

from vibesensor.ingest.protocol_messages import DataMessage, HelloMessage
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.ingest.sensor_payloads import snapshot_for_api


def test_registry_sequence_gap() -> None:
    registry = SensorRegistry()
    sensor_id = bytes.fromhex("aabbccddeeff")

    hello = HelloMessage(
        sensor_id=sensor_id,
        control_port=9010,
        sample_rate_hz=800,
        name="node-1",
        firmware_version="fw",
    )
    registry.update_from_hello(hello, ("10.4.0.2", 9010), now=1.0)

    samples = np.zeros((200, 3), dtype=np.int16)
    msg0 = DataMessage(sensor_id=sensor_id, seq=0, t0_us=10, sample_count=200, samples=samples)
    msg1 = DataMessage(sensor_id=sensor_id, seq=2, t0_us=20, sample_count=200, samples=samples)
    registry.update_from_data(msg0, ("10.4.0.2", 50000), now=2.0)
    registry.update_from_data(msg1, ("10.4.0.2", 50000), now=3.0)

    row = snapshot_for_api(registry)[0]
    assert row["frames_total"] == 2
    assert row["dropped_frames"] == 1
    assert row["mac_address"] == "aa:bb:cc:dd:ee:ff"


def test_registry_rejects_far_behind_duplicate_without_clearing_dedup() -> None:
    registry = SensorRegistry()
    sensor_id = bytes.fromhex("aabbccddeeff")

    hello = HelloMessage(
        sensor_id=sensor_id,
        control_port=9010,
        sample_rate_hz=800,
        name="node-1",
        firmware_version="fw",
    )
    registry.update_from_hello(hello, ("10.4.0.2", 9010), now=1.0)

    samples = np.zeros((200, 3), dtype=np.int16)
    registry.update_from_data(
        DataMessage(sensor_id=sensor_id, seq=1, t0_us=1_000_000, sample_count=200, samples=samples),
        ("10.4.0.2", 50000),
        now=2.0,
    )
    registry.update_from_data(
        DataMessage(
            sensor_id=sensor_id,
            seq=10,
            t0_us=1_250_000,
            sample_count=200,
            samples=samples,
        ),
        ("10.4.0.2", 50000),
        now=3.0,
    )

    result = registry.update_from_data(
        DataMessage(sensor_id=sensor_id, seq=1, t0_us=1_000_000, sample_count=200, samples=samples),
        ("10.4.0.2", 50000),
        now=4.0,
    )

    record = registry.get(sensor_id.hex())
    assert record is not None
    assert result.is_duplicate is True
    assert result.reset_detected is False
    assert record.frames_total == 2
    assert record.duplicates_received == 1
    assert record.last_t0_us == 1_250_000


def test_registry_detects_sensor_reset_on_large_sequence_backstep() -> None:
    registry = SensorRegistry()
    sensor_id = bytes.fromhex("aabbccddeeff")
    hello = HelloMessage(
        sensor_id=sensor_id,
        control_port=9010,
        sample_rate_hz=800,
        name="node",
        firmware_version="fw",
    )
    registry.update_from_hello(hello, ("10.4.0.2", 9010), now=1.0)
    samples = np.zeros((200, 3), dtype=np.int16)
    registry.update_from_data(
        DataMessage(
            sensor_id=sensor_id,
            seq=5000,
            t0_us=1_000_000,
            sample_count=200,
            samples=samples,
        ),
        ("10.4.0.2", 50000),
        now=2.0,
    )
    result = registry.update_from_data(
        DataMessage(
            sensor_id=sensor_id,
            seq=10,
            t0_us=1_250_000,
            sample_count=200,
            samples=samples,
        ),
        ("10.4.0.2", 50000),
        now=3.0,
    )
    assert result.reset_detected is True
    row = snapshot_for_api(registry)[0]
    assert row["dropped_frames"] == 0


def test_duplicate_does_not_inflate_frames_total() -> None:
    """Duplicate retransmits must not inflate the frames_total counter."""
    registry, sensor_id = _make_registry_with_hello()

    for seq in range(5):
        msg = _data_msg(sensor_id, seq, seq * 10000)
        registry.update_from_data(msg, ("10.4.0.2", 50000), now=2.0 + seq)

    # Retransmit seq=2 and seq=3
    for seq in (2, 3):
        msg = _data_msg(sensor_id, seq, seq * 10000)
        registry.update_from_data(msg, ("10.4.0.2", 50000), now=10.0 + seq)

    row = snapshot_for_api(registry)[0]
    assert row["frames_total"] == 5
    assert registry.get(sensor_id.hex()).duplicates_received == 2
    assert row["dropped_frames"] == 0


def test_out_of_order_packet_is_marked_late_without_rewinding_live_state() -> None:
    """A late non-duplicate frame should not mutate the live sequence state."""
    registry, sensor_id = _make_registry_with_hello()

    # Send seq 0, 2 (skip 1), then 1 arrives late
    for seq in (0, 2):
        msg = _data_msg(sensor_id, seq, seq * 10000)
        registry.update_from_data(msg, ("10.4.0.2", 50000), now=2.0 + seq)

    msg1 = _data_msg(sensor_id, 1, 10000)
    r = registry.update_from_data(msg1, ("10.4.0.2", 50000), now=5.0)
    assert r.is_duplicate is False
    assert r.is_late is True

    row = snapshot_for_api(registry)[0]
    assert row["frames_total"] == 2
    assert row["dropped_frames"] == 1
    assert registry.get(sensor_id.hex()).duplicates_received == 0
    assert registry.get(sensor_id.hex()).last_seq == 2
    assert registry.get(sensor_id.hex()).last_t0_us == 20_000


def test_reset_clears_seen_seqs() -> None:
    """After a sensor reset, the same low seq numbers should be accepted again."""
    registry, sensor_id = _make_registry_with_hello()

    # First session: seq 5000
    msg_high = _data_msg(sensor_id, 5000, 1_000_000)
    registry.update_from_data(msg_high, ("10.4.0.2", 50000), now=2.0)

    # Reset: seq drops to 0
    msg_low = _data_msg(sensor_id, 0, 2_000_000)
    r = registry.update_from_data(msg_low, ("10.4.0.2", 50000), now=3.0)
    assert r.reset_detected is True
    assert r.is_duplicate is False

    # seq 1 after reset should also be accepted
    msg_1 = _data_msg(sensor_id, 1, 2_010_000)
    r2 = registry.update_from_data(msg_1, ("10.4.0.2", 50000), now=4.0)
    assert r2.is_duplicate is False

    row = snapshot_for_api(registry)[0]
    assert row["frames_total"] == 3
    assert registry.get(sensor_id.hex()).duplicates_received == 0


def test_rebooted_sensor_with_rewound_clock_starts_a_new_session() -> None:
    """A rebooted sensor restarts seq and device time; its frames must not be dropped as late."""
    registry, sensor_id = _make_registry_with_hello()

    # Previous session ran for a while: seq 400, t0 = 60 s (server-synced clock).
    registry.update_from_data(_data_msg(sensor_id, 400, 60_000_000), ("10.4.0.2", 50000), now=2.0)

    # After a reboot: seq restarts near 0 and t0 restarts on the unsynced device clock.
    r = registry.update_from_data(_data_msg(sensor_id, 1, 250_000), ("10.4.0.2", 50000), now=3.0)
    assert r.reset_detected is True
    assert r.is_late is False
    assert r.is_duplicate is False

    r2 = registry.update_from_data(_data_msg(sensor_id, 2, 500_000), ("10.4.0.2", 50000), now=3.25)
    assert r2.is_late is False
    record = registry.get(sensor_id.hex())
    assert record.last_seq == 2
    assert record.last_t0_us == 500_000


def test_reordered_frame_slightly_behind_is_still_late() -> None:
    """Millisecond-scale reordering must keep the late-packet path, not a session reset."""
    registry, sensor_id = _make_registry_with_hello()
    registry.update_from_data(_data_msg(sensor_id, 400, 60_000_000), ("10.4.0.2", 50000), now=2.0)

    r = registry.update_from_data(
        _data_msg(sensor_id, 399, 59_750_000), ("10.4.0.2", 50000), now=2.1
    )
    assert r.is_late is True
    assert r.reset_detected is False


def test_short_session_restart_beyond_dedup_window_not_flagged_as_duplicate() -> None:
    """Short-session restart must not depend on the dedup window retaining seq=0.

    Reproduces the E2E failure where the simulator runs twice with the same
    sensor IDs but fewer than 1000 frames (below the hard-reset threshold).
    """
    registry, sensor_id = _make_registry_with_hello()

    # First session: seq 0..199 (below the hard-reset threshold, but well past
    # the 128-entry dedup window so the second session cannot rely on seen-seq
    # retention for restart handling).
    for seq in range(200):
        msg = _data_msg(sensor_id, seq, seq * 10000)
        registry.update_from_data(msg, ("10.4.0.2", 50000), now=2.0 + seq * 0.01)

    row = snapshot_for_api(registry)[0]
    assert row["frames_total"] == 200
    assert registry.get(sensor_id.hex()).duplicates_received == 0

    # Second session: simulator restarts, seq goes back to 0
    for seq in range(50):
        msg = _data_msg(sensor_id, seq, 3_000_000 + seq * 10000)
        r = registry.update_from_data(msg, ("10.4.0.2", 50000), now=5.0 + seq * 0.01)
        assert r.is_duplicate is False, f"seq={seq} wrongly flagged as duplicate"

    row2 = snapshot_for_api(registry)[0]
    assert row2["frames_total"] == 250
    assert registry.get(sensor_id.hex()).duplicates_received == 0


def test_ultra_short_session_restart_not_flagged_as_duplicate() -> None:
    """A four-frame restart must not drop the next seq=0..3 window."""
    registry, sensor_id = _make_registry_with_hello()

    for seq in range(4):
        msg = _data_msg(sensor_id, seq, seq * 10_000)
        registry.update_from_data(msg, ("10.4.0.2", 50000), now=2.0 + seq * 0.01)

    row = snapshot_for_api(registry)[0]
    assert row["frames_total"] == 4
    assert registry.get(sensor_id.hex()).duplicates_received == 0

    for seq in range(4):
        msg = _data_msg(sensor_id, seq, 100_000 + seq * 10_000)
        r = registry.update_from_data(msg, ("10.4.0.2", 50000), now=5.0 + seq * 0.01)
        assert r.is_duplicate is False, f"seq={seq} wrongly flagged as duplicate"

    row2 = snapshot_for_api(registry)[0]
    assert row2["frames_total"] == 8
    assert registry.get(sensor_id.hex()).duplicates_received == 0


def test_a_sequence_counter_wrapping_past_32_bits_is_one_unbroken_stream() -> None:
    registry = SensorRegistry()
    sensor_id = bytes.fromhex("aabbccddeeff")
    registry.update_from_hello(
        HelloMessage(
            sensor_id=sensor_id,
            control_port=9010,
            sample_rate_hz=800,
            name="node-1",
            firmware_version="fw",
        ),
        ("10.4.0.2", 9010),
        now=1.0,
    )
    samples = np.zeros((200, 3), dtype=np.int16)

    def send(index: int):  # type: ignore[no-untyped-def]
        seq = (0xFFFFFFFF - 199 + index) & 0xFFFFFFFF
        message = DataMessage(
            sensor_id=sensor_id, seq=seq, t0_us=index * 250_000, sample_count=200, samples=samples
        )
        return registry.update_from_data(message, ("10.4.0.2", 50000), now=2.0 + index * 0.25)

    results = [send(index) for index in range(400)]
    resent = send(398)  # an unacknowledged frame sent again, 200 frames past the wrap

    assert not any(result.reset_detected for result in results)
    assert resent.is_duplicate
    row = snapshot_for_api(registry)[0]
    assert row["frames_total"] == 400
    assert row["dropped_frames"] == 0


def test_a_restart_after_a_long_session_is_one_reset_not_one_per_frame() -> None:
    """Counter back by more than 1000 with a t0 that did not rewind: one new session.

    The restart flushes the live buffer and forgets the clock sync once; the new
    session's next frames continue it.
    """
    registry, sensor_id = _make_registry_with_hello()
    mono = 2.0
    for seq in range(2000):
        registry.update_from_data(
            _data_msg(sensor_id, seq, 10_000_000 + seq * 250_000),
            ("10.4.0.2", 50000),
            now=mono,
            now_mono=mono,
        )
        mono += 0.25
    # The sender restarts 30 s later; its fresh clock reads later than its last frame.
    mono += 30.0
    t0_us = 10_000_000 + 2000 * 250_000 + 5_000_000
    results = []
    for seq in range(20):
        results.append(
            registry.update_from_data(
                _data_msg(sensor_id, seq, t0_us + seq * 250_000),
                ("10.4.0.2", 50000),
                now=mono,
                now_mono=mono,
            )
        )
        mono += 0.25

    record = registry.get(sensor_id.hex())
    assert record is not None
    assert [result.reset_detected for result in results] == [True] + [False] * 19
    assert [result.is_late or result.is_duplicate for result in results] == [False] * 20
    assert record.last_seq == 19
    assert record.frames_dropped == 0
