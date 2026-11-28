"""Whether a run's metadata carries enough for order references."""

from __future__ import annotations

import pytest

from vibesensor.recording.run_metadata import run_metadata_from_mapping
from vibesensor.recording.run_metadata_builder import order_reference_context_complete


class TestOrderReferenceContextComplete:
    @pytest.mark.parametrize(
        ("metadata_payload", "expected"),
        [
            (
                {
                    "run_id": "run-1",
                    "start_time_utc": "2025-01-01T00:00:00Z",
                    "sensor_model": "fixture-sensor",
                    "raw_sample_rate_hz": 800,
                    "analysis_settings_snapshot": {
                        "tire_width_mm": 255.0,
                        "tire_aspect_pct": 40.0,
                        "rim_in": 19.0,
                        "final_drive_ratio": 3.15,
                        "current_gear_ratio": 0.81,
                    },
                },
                True,
            ),
            (
                {
                    "run_id": "run-legacy",
                    "start_time_utc": "2025-01-01T00:00:00Z",
                    "sensor_model": "fixture-sensor",
                    "raw_sample_rate_hz": 800,
                    "tire_width_mm": 255.0,
                    "tire_aspect_pct": 40.0,
                    "rim_in": 19.0,
                    "final_drive_ratio": 3.15,
                    "current_gear_ratio": 0.81,
                },
                False,
            ),
        ],
        ids=["nested-snapshot", "flat-legacy-aliases"],
    )
    def test_order_reference_context_uses_only_canonical_nested_metadata(
        self,
        metadata_payload: dict[str, object],
        expected: bool,
    ) -> None:
        metadata = run_metadata_from_mapping(
            metadata_payload,
        )

        assert order_reference_context_complete(metadata) is expected
