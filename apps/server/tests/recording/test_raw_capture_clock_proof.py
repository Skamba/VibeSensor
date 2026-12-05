"""Per-sensor clock proof stored in raw-capture manifests."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import numpy as np
import pytest
from test_support.clock_sync import complete_clock_sync
from test_support.history_db_lifecycle import create_recording_run

from vibesensor.ingest.protocol_messages import AckMessage, DataMessage, HelloMessage
from vibesensor.ingest.registry import SensorRegistry
from vibesensor.recording import recorder as recorder_module
from vibesensor.recording.raw_capture_writer import RunRawCaptureWriter
from vibesensor.recording.recorder import _snapshot_raw_capture_sensor_sync

_SENSOR_ID = "aabbccddeeff"
_START_S = 1_000.0
_FRAME_SAMPLES = 80
_RATE_HZ = 800


class _Clock:
    def __init__(self, now_s: float) -> None:
        self.now_s = now_s


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """The server's monotonic clock as the clock-proof snapshot reads it."""
    fake = _Clock(_START_S)
    monkeypatch.setattr(recorder_module, "time", SimpleNamespace(monotonic=lambda: fake.now_s))
    return fake


def _registry() -> SensorRegistry:
    registry = SensorRegistry()
    registry.update_from_hello(
        HelloMessage(
            sensor_id=bytes.fromhex(_SENSOR_ID),
            control_port=9010,
            sample_rate_hz=_RATE_HZ,
            frame_samples=_FRAME_SAMPLES,
            name="node",
            firmware_version="fw",
        ),
        ("10.4.0.2", 50000),
        now=1.0,
        now_mono=_START_S - 2.0,
    )
    return registry


def _sync_with_round_trip(registry: SensorRegistry, *, at_s: float, round_trip_us: int) -> None:
    """Both sync exchanges (measure, then apply) with the given round trip, offset 0."""
    for cmd_seq, applies_offset in ((1, False), (2, True)):
        send_us = int(at_s * 1_000_000) + cmd_seq
        registry.mark_sync_sent(
            _SENSOR_ID, cmd_seq, sync_send_us=send_us, sync_applies_offset=applies_offset
        )
        device_us = send_us + round_trip_us // 2
        registry.update_from_ack(
            AckMessage(
                sensor_id=bytes.fromhex(_SENSOR_ID),
                cmd_seq=cmd_seq,
                status=0,
                device_receive_us=device_us,
                device_send_us=device_us,
            ),
            now_mono=(send_us + round_trip_us) / 1_000_000,
        )


def _stream_synced_frames(registry: SensorRegistry, *, duration_s: float, lag_s: float) -> float:
    """Frames stamped on the server clock, each received *lag_s* after its last sample."""
    frame_s = _FRAME_SAMPLES / _RATE_HZ
    frame = 0
    arrival_s = _START_S
    while (frame + 1) * frame_s <= duration_s:
        t0_s = _START_S + frame * frame_s
        arrival_s = t0_s + frame_s + lag_s
        registry.update_from_data(
            DataMessage(
                sensor_id=bytes.fromhex(_SENSOR_ID),
                seq=frame + 1,
                t0_us=int(t0_s * 1_000_000),
                sample_count=_FRAME_SAMPLES,
                samples=np.zeros((_FRAME_SAMPLES, 3), dtype=np.int16),
            ),
            ("10.4.0.2", 50000),
            now_mono=arrival_s,
        )
        frame += 1
    return arrival_s


@pytest.mark.parametrize(
    ("sync_age_s", "round_trip_us", "expected_proof"),
    [
        pytest.param(1.0, 2_000, "verified", id="fresh"),
        # Acknowledged just after the proof read the clock (a finalize thread
        # takes it while the event loop handles the ACK): fresher than fresh.
        pytest.param(-0.001, 2_000, "verified", id="acknowledged-as-the-proof-is-taken"),
        pytest.param(16.0, 2_000, "stale_sync", id="older-than-15-s"),
        pytest.param(1.0, 60_000, "high_rtt", id="round-trip-over-50-ms"),
        pytest.param(None, 0, "missing_sync", id="never-synced"),
    ],
)
def test_the_proof_names_why_a_sync_does_not_place_the_sensor(
    clock: _Clock, sync_age_s: float | None, round_trip_us: int, expected_proof: str
) -> None:
    registry = _registry()
    if sync_age_s is not None:
        _sync_with_round_trip(registry, at_s=clock.now_s - sync_age_s, round_trip_us=round_trip_us)

    proof = _snapshot_raw_capture_sensor_sync(registry, (_SENSOR_ID,))[_SENSOR_ID]

    assert proof.proof_state == expected_proof
    assert proof.clock_domain == (
        "server_monotonic" if expected_proof == "verified" else "unverified"
    )
    assert proof.observed_monotonic_us == int(clock.now_s * 1_000_000)


def test_a_sensor_the_registry_no_longer_holds_has_no_proof(clock: _Clock) -> None:
    proof = _snapshot_raw_capture_sensor_sync(SensorRegistry(), (_SENSOR_ID,))[_SENSOR_ID]

    assert (proof.proof_state, proof.clock_domain) == ("missing_registry_record", "unverified")


@pytest.mark.parametrize(
    ("lag_s", "expected_proof"),
    [
        pytest.param(0.05, "verified", id="stamps-in-real-time"),
        # Stamps 4 s behind their arrival: more than the sensor ever holds a frame.
        pytest.param(4.0, "timing_unreliable", id="stamps-behind-real-time"),
    ],
)
def test_a_fresh_sync_does_not_prove_timestamps_the_timing_guard_flagged(
    clock: _Clock, lag_s: float, expected_proof: str
) -> None:
    registry = _registry()
    complete_clock_sync(registry, _SENSOR_ID, now_mono_s=_START_S - 1.0)
    # Past the guard's 5 s settling time and one 20 s window.
    last_arrival_s = _stream_synced_frames(registry, duration_s=30.0, lag_s=lag_s)
    clock.now_s = last_arrival_s + 0.5
    complete_clock_sync(registry, _SENSOR_ID, now_mono_s=clock.now_s - 0.5)

    proof = _snapshot_raw_capture_sensor_sync(registry, (_SENSOR_ID,))[_SENSOR_ID]

    assert proof.proof_state == expected_proof


def _capture_writer(history_db, registry: SensorRegistry) -> RunRawCaptureWriter:
    create_recording_run(history_db, "run")
    writer = RunRawCaptureWriter(
        history_db=history_db,
        logger=logging.getLogger(__name__),
        sensor_sync_snapshotter=lambda sensor_ids: _snapshot_raw_capture_sensor_sync(
            registry, sensor_ids
        ),
    )
    writer.start_run("run", run_start_monotonic_us=int(_START_S * 1_000_000))
    return writer


def _capture_chunks(writer: RunRawCaptureWriter, clock: _Clock, *, until_s: float) -> None:
    """A synced sensor's chunks, one every 250 ms, each captured as it arrives."""
    t0_s = _START_S
    while t0_s <= until_s:
        clock.now_s = t0_s + 0.26
        writer.capture_raw_samples(
            sensor_id=_SENSOR_ID,
            sample_rate_hz=_RATE_HZ,
            t0_us=int(t0_s * 1_000_000),
            samples=np.zeros((200, 3), dtype=np.int16),
        )
        t0_s += 0.25


@pytest.mark.parametrize(
    "quiet_before_stop_s",
    [
        # A run stops itself after 60 s without data.
        pytest.param(61.0, id="no-data-auto-stop"),
        # Another sensor kept the run going; the registry evicted this one (120 s).
        pytest.param(200.0, id="evicted-before-stop"),
    ],
)
def test_a_sensor_that_went_quiet_before_stop_keeps_the_proof_of_its_last_chunk(
    history_db, clock: _Clock, quiet_before_stop_s: float
) -> None:
    """Silence after a sensor's last chunk says nothing about the clock its chunks
    were stamped on: the proof is that of the sync in force at its last chunk."""
    registry = _registry()
    complete_clock_sync(registry, _SENSOR_ID, now_mono_s=_START_S)
    writer = _capture_writer(history_db, registry)
    _capture_chunks(writer, clock, until_s=_START_S + 10.0)
    last_chunk_s = clock.now_s
    clock.now_s += quiet_before_stop_s
    registry.evict_stale(now_mono=clock.now_s)

    result = writer.finalize_run("run")
    assert writer.shutdown(timeout_s=2.0)

    assert result.manifest is not None
    (sensor,) = result.manifest.sensors
    assert sensor.clock_sync is not None
    assert sensor.clock_sync.proof_state == "verified"
    assert sensor.clock_sync.observed_monotonic_us == int(last_chunk_s * 1_000_000)


def test_a_sensor_whose_sync_went_stale_while_it_streamed_fails_the_proof(
    history_db, clock: _Clock
) -> None:
    """No sync for 20 s while chunks kept coming: those chunks are not proven to be
    on the server clock, however long the sensor was quiet before Stop."""
    registry = _registry()
    complete_clock_sync(registry, _SENSOR_ID, now_mono_s=_START_S)
    writer = _capture_writer(history_db, registry)
    _capture_chunks(writer, clock, until_s=_START_S + 20.0)
    last_chunk_s = clock.now_s
    clock.now_s += 61.0

    result = writer.finalize_run("run")
    assert writer.shutdown(timeout_s=2.0)

    assert result.manifest is not None
    (sensor,) = result.manifest.sensors
    assert sensor.clock_sync is not None
    assert sensor.clock_sync.proof_state == "stale_sync"
    assert sensor.clock_sync.observed_monotonic_us == int(last_chunk_s * 1_000_000)
