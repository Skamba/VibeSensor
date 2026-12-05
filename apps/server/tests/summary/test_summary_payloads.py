"""Analysis summary payloads: built, stored, reloaded and projected for history intact."""

from __future__ import annotations

import json
import random

import pytest
from test_support.analysis import run_analysis, summarize_mappings
from test_support.core import ALL_WHEEL_SENSORS, standard_metadata
from test_support.findings import make_finding_payload
from test_support.synthetic_samples import make_fault_samples, make_noise_samples, make_sample

from vibesensor.analysis._sample_metrics import noise_baseline_db
from vibesensor.common.json_utils import json_text_dumps
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_evidence import FindingEvidence
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.history.projection import (
    project_analysis_summary,
)
from vibesensor.summary.analysis_metadata import report_analysis_metadata_from_mapping
from vibesensor.summary.fallback_reasons import derive_report_fallback_reasons
from vibesensor.summary.finding_fields import (
    finding_payload_from_domain,
)
from vibesensor.summary.reconstruction import (
    test_run_from_summary as _test_run_from_summary,
)
from vibesensor.summary.run_context_warning import (
    WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
    RunContextWarning,
    normalize_run_context_warnings,
)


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


def test_projection_keeps_strength_metric_when_evidence_exists_without_nested_strength() -> None:
    payload = finding_payload_from_domain(
        Finding(
            finding_id="F001",
            suspected_source=VibrationSource.WHEEL_TIRE,
            vibration_strength_db=22.3,
            evidence=FindingEvidence(
                match_rate=0.8,
                presence_ratio=0.9,
                burstiness=0.1,
                spatial_concentration=0.7,
                frequency_correlation=0.6,
                speed_uniformity=0.5,
                spatial_uniformity=0.4,
                snr_db=15.0,
            ),
        )
    )

    assert payload["amplitude_metric"]["value"] == 22.3
    assert payload["evidence_metrics"]["vibration_strength_db"] == 22.3


_REFERENCE_CONTEXT_WARNING = RunContextWarning(
    code=WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
    severity="warn",
    applies_to="order_analysis",
    title={"_i18n_key": "RUN_CONTEXT_WARNING_REFERENCE_INCOMPLETE_TITLE"},
    detail={"_i18n_key": "RUN_CONTEXT_WARNING_REFERENCE_INCOMPLETE_DETAIL"},
)


def test_normalize_run_context_warnings_keeps_wire_payload_shape() -> None:
    warnings = normalize_run_context_warnings(
        [
            {
                "code": WARNING_CODE_REFERENCE_CONTEXT_INCOMPLETE,
                "severity": "warn",
                "applies_to": "order_analysis",
                "title": {"_i18n_key": "RUN_CONTEXT_WARNING_REFERENCE_INCOMPLETE_TITLE"},
                "detail": {"_i18n_key": "RUN_CONTEXT_WARNING_REFERENCE_INCOMPLETE_DETAIL"},
            },
            "skip-me",
        ]
    )

    assert warnings == [_REFERENCE_CONTEXT_WARNING]


def _canonical_metadata() -> dict[str, object]:
    return {
        "active_car_snapshot": {
            "name": "Guard Car",
            "type": "sedan",
        }
    }


def test_project_analysis_summary_projects_run_suitability_from_reconstructed_test_run() -> None:
    summary = {
        "run_id": "run-001",
        "metadata": _canonical_metadata(),
        "findings": [make_finding_payload(finding_id="F001", confidence=0.8)],
        "top_causes": [make_finding_payload(finding_id="F001", confidence=0.8)],
        "run_suitability": [
            {"check_key": "speed_profile", "state": "warn"},
        ],
    }

    projected, test_run = project_analysis_summary(summary)

    assert test_run.suitability is not None
    assert projected["run_suitability"] == [
        {
            "check_key": "speed_profile",
            "state": "warn",
            "explanation": test_run.suitability.checks[0].explanation_i18n_ref(),
        }
    ]


def _minimal_summary(**overrides: object) -> dict[str, object]:
    """Build a minimal SummaryData dict with overrides."""
    base: dict[str, object] = {
        "file_name": "test",
        "run_id": "run-1",
        "rows": 10,
        "duration_s": 5.0,
        "lang": "en",
        "report_date": "2025-01-01T10:00:00Z",
        "metadata": {
            "run_id": "run-1",
            "active_car_snapshot": {"name": "Test Car"},
        },
        "findings": [],
        "top_causes": [],
        "speed_stats": {
            "min_kmh": 50.0,
            "max_kmh": 100.0,
            "mean_kmh": 75.0,
            "stddev_kmh": 10.0,
            "range_kmh": 50.0,
            "steady_speed": False,
        },
        "most_likely_origin": {
            "location": "front_left",
            "alternative_locations": [],
            "suspected_source": "wheel/tire",
            "dominance_ratio": 2.0,
            "weak_spatial_separation": False,
        },
        "sensor_locations": ["front_left", "front_right"],
        "sensor_count_used": 2,
        "start_time_utc": "2025-01-01T10:00:00Z",
        "end_time_utc": "2025-01-01T10:00:05Z",
        "raw_sample_rate_hz": 100.0,
        "sensor_model": "MPU6050",
        "firmware_version": "1.0.0",
        "run_suitability": [],
        "warnings": [],
        "sensor_intensity_by_location": [],
    }
    base.update(overrides)
    raw_metadata = base.get("metadata")
    raw_run_id = str(base.get("run_id") or "").strip()
    if isinstance(raw_metadata, dict) and raw_metadata and raw_run_id:
        metadata = dict(raw_metadata)
        metadata.setdefault("run_id", raw_run_id)
        base["metadata"] = metadata
    return base


class TestSummaryHelpers:
    def test_test_run_from_summary_enriches_primary_origin_from_summary_payload(self) -> None:
        summary = _minimal_summary(
            top_causes=[
                {
                    "finding_id": "F001",
                    "suspected_source": "wheel/tire",
                    "strongest_location": "rear left",
                    "strongest_speed_band": "80-90 km/h",
                    "confidence": 0.83,
                }
            ],
            most_likely_origin={
                "location": "rear left / front right",
                "alternative_locations": ["front right"],
                "weak_spatial_separation": True,
                "dominance_ratio": 1.3,
            },
        )
        test_run = _test_run_from_summary(summary)
        primary = test_run.primary_finding
        assert primary is not None
        assert primary.location is not None
        assert primary.origin is not None
        assert primary.origin.summary_location == "rear left / front right"
        assert primary.origin.has_sufficient_location is True

    def test_summary_origin_enrichment_skips_other_duplicate_f_peak_findings(self) -> None:
        summary = _minimal_summary(
            findings=[
                {
                    "finding_id": "F_PEAK",
                    "finding_key": "peak_a",
                    "suspected_source": "wheel/tire",
                    "strongest_location": "rear left",
                    "strongest_speed_band": "80-90 km/h",
                    "confidence": 0.83,
                    "frequency_hz": 13.2,
                },
                {
                    "finding_id": "F_PEAK",
                    "finding_key": "peak_b",
                    "suspected_source": "wheel/tire",
                    "strongest_location": "front right",
                    "strongest_speed_band": "80-90 km/h",
                    "confidence": 0.62,
                    "frequency_hz": 26.4,
                },
            ],
            top_causes=[
                {
                    "finding_id": "F_PEAK",
                    "finding_key": "peak_a",
                    "suspected_source": "wheel/tire",
                    "strongest_location": "rear left",
                    "strongest_speed_band": "80-90 km/h",
                    "confidence": 0.83,
                    "frequency_hz": 13.2,
                }
            ],
            most_likely_origin={
                "location": "rear left / front right",
                "alternative_locations": ["front right"],
                "weak_spatial_separation": True,
            },
        )
        test_run = _test_run_from_summary(summary)
        primary = test_run.primary_finding
        assert primary is not None
        assert primary.origin is not None
        assert primary.origin.summary_location == "rear left / front right"

        findings_by_key = {finding.finding_key: finding for finding in test_run.findings}
        secondary = findings_by_key["peak_b"]
        assert secondary.origin is not None
        assert secondary.origin.has_sufficient_location is False
        assert secondary.origin.summary_location == "unknown"
        assert secondary.location is None
        assert secondary.strongest_location == "front right"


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


def _stored(summary: object) -> dict[str, object]:
    """*summary* as the history database stores and reads it back (JSON text)."""
    return json.loads(json_text_dumps(summary))


def test_a_run_with_no_top_cause_is_projected_with_none() -> None:
    # Peaks at random frequencies: findings, none strong enough to surface.
    rng = random.Random(3)
    rows = [
        make_sample(
            t_s=float(second),
            speed_kmh=40.0 + second,
            sensor_name=sensor,
            top_peaks=[{"hz": rng.uniform(5.0, 150.0), "amp": 0.004} for _ in range(3)],
            vibration_strength_db=8.0,
            strength_floor_amp_g=0.003,
        )
        for second in range(60)
        for sensor in ALL_WHEEL_SENSORS
    ]
    summary = _stored(run_analysis(rows))
    assert summary["top_causes"] == []
    assert [finding["finding_id"] for finding in summary["findings"]] == ["F001", "F002", "F003"]

    projected, _test_run = project_analysis_summary(summary)

    assert projected["top_causes"] == []


def test_a_stored_runs_top_causes_reload_as_its_own_findings() -> None:
    # A top cause's payload carries the signatures of its source group, so it
    # differs from its finding's payload: it is the same finding all the same.
    rows: list[dict[str, object]] = []
    for index, speed in enumerate([50, 70, 90]):
        rows += make_fault_samples(
            fault_sensor="front-left",
            sensors=list(ALL_WHEEL_SENSORS),
            speed_kmh=speed,
            n_samples=12,
            start_t_s=index * 12.0,
        )
    summary = _stored(run_analysis(rows))
    (top_cause,) = summary["top_causes"]
    (finding,) = [f for f in summary["findings"] if f["finding_id"] == top_cause["finding_id"]]
    assert top_cause != finding

    test_run = _test_run_from_summary(summary)

    assert [f.finding_id for f in test_run.findings] == [
        f["finding_id"] for f in summary["findings"]
    ]
    assert [f.finding_id for f in test_run.top_causes] == [top_cause["finding_id"]]
