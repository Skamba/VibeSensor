from __future__ import annotations

from vibesensor.recording.run_metadata import (
    run_finalization_stages_from_payload,
    run_raw_capture_finalize_from_payload,
    run_sensor_snapshot_to_json_object,
    run_sensor_snapshots_from_payload,
)


def test_metadata_sections_decode_sensor_snapshot_map_and_list_payloads() -> None:
    snapshots = run_sensor_snapshots_from_payload(
        {
            # Older run metadata stored these snapshots under "client" names.
            "sensor-b": {
                "client_name": "Rear",
                "location_code": "rear",
                "sample_rate_hz": "800",
            },
            "sensor-a": {
                "sensor_id": "sensor-a",
                "display_name": "Front",
                "location_code": "front",
                "mount_orientation": "radial",
            },
            "invalid": "skip",
        }
    )
    list_snapshots = run_sensor_snapshots_from_payload(
        [{"client_id": "sensor-c", "location_code": "center"}]
    )

    assert [snapshot.sensor_id for snapshot in snapshots] == ["sensor-a", "sensor-b"]
    assert snapshots[1].display_name == "Rear"
    assert snapshots[1].sample_rate_hz == 800
    assert run_sensor_snapshot_to_json_object(snapshots[0]) == {
        "sensor_id": "sensor-a",
        "display_name": "Front",
        "location_code": "front",
        "mount_orientation": "radial",
    }
    assert list_snapshots[0].sensor_id == "sensor-c"


def test_metadata_sections_decode_finalize_and_stage_payloads() -> None:
    finalize = run_raw_capture_finalize_from_payload(
        {"status": "timeout", "queue_depth": "3", "error_summary": "slow flush"}
    )
    invalid_finalize = run_raw_capture_finalize_from_payload({"status": "unknown"})
    stages = run_finalization_stages_from_payload(
        [
            {
                "stage_name": "FinalizeRawCaptureStage",
                "status": "degraded",
                "duration_ms": "-4",
                "artifacts_created": ["raw_capture_manifest"],
                "warnings": ["timeout"],
                "diagnostic_context": {"queue_depth": 3},
            },
            {"stage_name": "", "status": "ok", "duration_ms": 1},
            {"stage_name": "BadStatus", "status": "unknown", "duration_ms": 1},
        ]
    )

    assert finalize is not None
    assert finalize.status == "timeout"
    assert finalize.queue_depth == 3
    assert invalid_finalize is None
    assert finalize.to_json_object() == {
        "status": "timeout",
        "queue_depth": 3,
        "error_summary": "slow flush",
    }
    assert len(stages) == 1
    assert stages[0].duration_ms == 0
    assert stages[0].to_json_object() == {
        "stage_name": "FinalizeRawCaptureStage",
        "status": "degraded",
        "duration_ms": 0,
        "artifacts_created": ["raw_capture_manifest"],
        "warnings": ["timeout"],
        "diagnostic_context": {"queue_depth": 3},
    }
