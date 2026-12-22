"""Analysis summary and finding payloads, and the report fallback reasons."""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter
from test_support.analysis import summarize_mappings
from test_support.core import ALL_WHEEL_SENSORS, standard_metadata
from test_support.synthetic_samples import make_noise_samples

from vibesensor.analysis._sample_metrics import noise_baseline_db
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_evidence import FindingEvidence
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.domain.location_hotspot import LocationHotspot
from vibesensor.domain.order_match import OrderMatchObservation
from vibesensor.summary.analysis_metadata import report_analysis_metadata_from_mapping
from vibesensor.summary.contracts import FindingPayload
from vibesensor.summary.fallback_reasons import derive_report_fallback_reasons
from vibesensor.summary.finding_fields import finding_payload_from_domain


def test_analysis_summary_is_assembled_from_the_analysis_result() -> None:
    samples = make_noise_samples(sensors=ALL_WHEEL_SENSORS, n_samples=20)
    metadata = standard_metadata(run_id="run-1", end_time_utc="2026-01-01T00:00:00Z")

    summary = summarize_mappings(metadata, samples, lang="en")

    assert summary["run_id"] == "run-1"
    assert summary["report_date"] == "2026-01-01T00:00:00Z"
    assert summary["rows"] == len(samples)
    assert summary["sensor_count_used"] == len(ALL_WHEEL_SENSORS)
    # Every sample's noise floor is 0.004 g: that is the run's noise baseline.
    assert summary["run_noise_baseline_db"] == pytest.approx(noise_baseline_db(0.004))


def test_a_finding_payload_carries_every_part_of_the_finding() -> None:
    finding = Finding(
        finding_id="F001",
        finding_key="wheel_1x",
        suspected_source=VibrationSource.WHEEL_TIRE,
        confidence=0.82,
        frequency_hz=43.5,
        order="1x wheel",
        cruise_fraction=0.67,
        phases_detected=("acceleration", "cruise"),
        vibration_strength_db=16.4,
        matched_points=(
            OrderMatchObservation(
                predicted_hz=42.0,
                matched_hz=43.5,
                rel_error=0.035,
                amp=0.18,
                location="front_left_wheel",
                t_s=12.5,
                speed_kmh=86.0,
                phase="cruise",
            ),
        ),
        evidence=FindingEvidence(
            match_rate=0.76,
            matched_samples=22,
            phase_confidences=(("cruise", 0.86),),
            vibration_strength_db=16.4,
        ),
        location=LocationHotspot(
            strongest_location="front_left_wheel",
            alternative_locations=("front_right_wheel",),
            location_count=4,
        ),
        signatures=("1x wheel",),
    )

    payload = finding_payload_from_domain(finding)
    TypeAdapter(FindingPayload).validate_python(payload)

    assert (payload["finding_id"], payload["finding_kind"]) == ("F001", "diagnostic")
    assert payload["suspected_source"] == "wheel/tire"
    assert payload["confidence_level"] == "strong"
    assert payload["amplitude_metric"]["value"] == 16.4
    assert payload["evidence_metrics"]["vibration_strength_db"] == 16.4
    assert payload["evidence_metrics"]["matched_samples"] == 22
    assert payload["evidence_metrics"]["per_phase_confidence"] == {"cruise": 0.86}
    assert payload["location_hotspot"]["ambiguous_locations"] == ["front_right_wheel"]
    assert payload["location_hotspot"]["location_count"] == 4
    assert payload["matched_points"][0]["matched_hz"] == 43.5
    assert payload["matched_points"][0]["phase"] == "cruise"
    assert payload["phase_evidence"] == {
        "cruise_fraction": 0.67,
        "phases_detected": ["acceleration", "cruise"],
    }
    assert payload["signatures_observed"] == ["1x wheel"]


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        (
            {"raw_capture_loss_policy_severity": "fatal", "raw_backed_sample_count": 10},
            ("raw_capture_loss_exceeded",),
        ),
        (
            {"raw_capture_available": False, "raw_capture_mode": "summary_only"},
            ("raw_capture_not_configured", "legacy_summary_only"),
        ),
        (
            {"raw_capture_finalize_status": "failed", "raw_capture_mode": "raw_backed"},
            ("raw_capture_finalize_failed",),
        ),
        ({"raw_capture_mode": "raw_backed", "raw_backed_sample_count": 10}, ()),
    ],
    ids=["fatal-loss", "no-raw-capture", "finalize-failed", "raw-backed"],
)
def test_report_says_why_raw_evidence_was_not_used(
    metadata: dict[str, object], expected: tuple[str, ...]
) -> None:
    reasons = derive_report_fallback_reasons(report_analysis_metadata_from_mapping(metadata))
    assert reasons == expected
