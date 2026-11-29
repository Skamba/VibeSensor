"""Focused coverage for raw-capture manifest JSON codecs."""

from __future__ import annotations

from vibesensor.recording.raw_capture import (
    RawCaptureLossStats,
    RawCaptureManifest,
    RawCaptureSensorClockSync,
    RawCaptureSensorLossStats,
    RawCaptureSensorManifest,
)


def _clock_sync() -> RawCaptureSensorClockSync:
    return RawCaptureSensorClockSync(
        clock_domain="server_monotonic",
        proof_state="verified",
        observed_monotonic_us=1_000,
        last_sync_monotonic_us=900,
        sync_offset_us=12,
        sync_rtt_us=8,
        max_sync_age_us=500,
        max_sync_rtt_us=20,
    )


def _sensor_manifest() -> RawCaptureSensorManifest:
    return RawCaptureSensorManifest(
        sensor_id="sensor-a",
        sample_rate_hz=800,
        data_file="sensor-a.raw",
        index_file="sensor-a.idx.jsonl",
        sample_count=4_000,
        chunk_count=16,
        bytes_written=32_000,
        first_t0_us=10,
        last_t0_us=4_010,
        clock_sync=_clock_sync(),
        declared_sample_rate_hz=820,
        sample_rate_proof_state="observed_consistent",
    )


def test_raw_capture_manifest_roundtrip_preserves_nested_state() -> None:
    manifest = RawCaptureManifest(
        run_id="run-123",
        relative_dir="raw/run-123",
        sensors=(_sensor_manifest(),),
        total_samples=4_000,
        total_bytes=32_000,
        created_at="2026-04-28T20:00:00Z",
        run_start_monotonic_us=10,
        sensor_losses=(
            RawCaptureSensorLossStats(
                sensor_id="sensor-a",
                losses=RawCaptureLossStats(
                    udp_ingest_queue_drop_count=1,
                    late_packet_chunk_count=2,
                ),
            ),
        ),
        losses=RawCaptureLossStats(
            udp_ingest_queue_drop_count=1,
            late_packet_chunk_count=2,
        ),
    )

    assert RawCaptureManifest.from_mapping(manifest.to_json_object()) == manifest


def test_raw_capture_manifest_omits_unset_optional_fields() -> None:
    manifest = RawCaptureManifest(
        run_id="run-123",
        relative_dir="raw/run-123",
        sensors=(
            RawCaptureSensorManifest(
                sensor_id="sensor-a",
                sample_rate_hz=800,
                data_file="sensor-a.raw",
                index_file="sensor-a.idx.jsonl",
                sample_count=4_000,
                chunk_count=16,
                bytes_written=32_000,
            ),
        ),
        total_samples=4_000,
        total_bytes=32_000,
        created_at="2026-04-28T20:00:00Z",
    )

    payload = manifest.to_json_object()

    assert "run_start_monotonic_us" not in payload
    assert "clock_sync" not in payload["sensors"][0]
    assert payload["sensor_losses"] == []


def test_raw_capture_manifest_decodes_schema_v1_payload() -> None:
    """Manifests persisted by the first raw-capture release still decode."""

    v1_payload = {
        "schema_version": 1,
        "storage_type": "run-directory-v1",
        "capture_mode": "full_run",
        "run_id": "run-1",
        "relative_dir": "run-1",
        "total_samples": 4_000,
        "total_bytes": 32_000,
        "created_at": "2025-01-01T00:00:00Z",
        "sensors": [
            {
                "client_id": "sensor-a",
                "sample_rate_hz": 800,
                "data_file": "sensor-a.raw",
                "index_file": "sensor-a.idx.jsonl",
                "sample_count": 4_000,
                "chunk_count": 16,
                "bytes_written": 32_000,
                "first_t0_us": 10,
                "last_t0_us": 4_010,
            }
        ],
    }

    manifest = RawCaptureManifest.from_mapping(v1_payload)

    assert manifest.schema_version == 1
    assert manifest.losses == RawCaptureLossStats()
    assert manifest.sensor_losses == ()
    sensor = manifest.sensors[0]
    assert sensor.clock_sync is None
    assert sensor.declared_sample_rate_hz == 800
    assert sensor.sample_rate_proof_state == "declared_only"


def test_raw_capture_sensor_manifest_defaults_declared_sample_rate_to_sample_rate() -> None:
    manifest = RawCaptureSensorManifest.from_mapping(
        {
            "client_id": "sensor-a",
            "sample_rate_hz": 800,
            "data_file": "sensor-a.raw",
            "index_file": "sensor-a.idx.jsonl",
            "sample_count": 4_000,
            "chunk_count": 16,
            "bytes_written": 32_000,
        }
    )

    assert manifest.declared_sample_rate_hz == 800
    # The sensor id is read and written under the stored key "client_id".
    assert manifest.sensor_id == "sensor-a"
    assert manifest.to_json_object()["client_id"] == "sensor-a"
    assert "sensor_id" not in manifest.to_json_object()
