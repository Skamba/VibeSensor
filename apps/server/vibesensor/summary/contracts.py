"""Shared analysis-summary contract: the persisted summary JSON and its HTTP schema.

``AnalysisSummary`` is the one definition of the persisted analysis summary
(``runs.analysis_json``) and of the ``HistoryRunResponse.analysis`` OpenAPI
schema.
Endpoint-specific HTTP wrappers stay in ``web.models.history``.
"""

from __future__ import annotations

from typing import Literal, Required, TypedDict

from pydantic import ConfigDict, with_config

from vibesensor.common.json_types import JsonSchemaObject, JsonSchemaValue
from vibesensor.summary.analysis_metadata import AnalysisMetadataPayload
from vibesensor.summary.diagnosis_contracts import ConfidenceLevelValue, DiagnosisPayload

_FORBID_EXTRA = ConfigDict(extra="forbid")
# Nested rows ignore unknown keys so older persisted summaries keep validating;
# without their own config they would inherit the parent's ``forbid``.
_IGNORE_EXTRA = ConfigDict(extra="ignore")

type PayloadObject = JsonSchemaObject
type PayloadValue = JsonSchemaValue


@with_config(_IGNORE_EXTRA)
class SensorLevel(TypedDict):
    """HTTP contract for an order's own level at one sensor (``SensorOrderLevel``).

    ``level_g`` is the order alone, read at its line in every window at the
    speeds it is heard (band RMS over the local floor); ``floor_g`` is that
    local floor; ``windows`` how many windows were read.
    """

    location: str
    level_g: float
    floor_g: float
    windows: int


@with_config(_IGNORE_EXTRA)
class MatchedPoint(TypedDict, total=False):
    """HTTP contract for one serialized finding matched-point observation."""

    t_s: float | None
    speed_kmh: float | None
    predicted_hz: float | None
    matched_hz: float | None
    rel_error: float | None
    amp: float | None
    location: str | None
    phase: str | None
    heard: bool


@with_config(_IGNORE_EXTRA)
class PhaseEvidence(TypedDict, total=False):
    """HTTP contract for optional driving-phase evidence attached to a finding."""

    cruise_fraction: float | None
    phases_detected: list[str]


@with_config(_IGNORE_EXTRA)
class LocationHotspotPayload(TypedDict, total=False):
    """HTTP contract for serialized location-hotspot evidence."""

    dominance_ratio: float | None
    location_count: int | None
    top_location: str | None
    ambiguous_location: bool | None
    ambiguous_locations: list[str]
    localization_confidence: float | None
    weak_spatial_separation: bool | None


@with_config(_IGNORE_EXTRA)
class FindingEvidenceMetrics(TypedDict, total=False):
    """HTTP contract for serialized evidence metrics attached to a finding."""

    match_rate: float | None
    global_match_rate: float | None
    focused_speed_band: str | None
    mean_relative_error: float | None
    mean_noise_floor_db: float | None
    snr_db: float | None
    vibration_strength_db: float | None
    possible_samples: int | None
    matched_samples: int | None
    frequency_correlation: float | None
    per_phase_confidence: dict[str, float] | None
    phases_with_evidence: int | None
    presence_ratio: float | None
    median_intensity_db: float | None
    p95_intensity_db: float | None
    max_intensity_db: float | None
    burstiness: float | None
    run_noise_baseline_db: float | None
    sample_count: int | None
    total_samples: int | None
    spatial_concentration: float | None
    spatial_uniformity: float | None
    speed_uniformity: float | None


@with_config(_IGNORE_EXTRA)
class SpeedBreakdownRow(TypedDict):
    """Typed HTTP contract for one speed-band aggregate row."""

    speed_range: str
    count: int
    mean_vibration_strength_db: float | None
    max_vibration_strength_db: float | None


@with_config(_IGNORE_EXTRA)
class PhaseSpeedBreakdownRow(TypedDict):
    """Typed HTTP contract for one phase-aware speed aggregate row."""

    phase: str
    count: int
    mean_speed_kmh: float | None
    max_speed_kmh: float | None
    mean_vibration_strength_db: float | None
    max_vibration_strength_db: float | None


@with_config(_FORBID_EXTRA)
class AmplitudeMetric(TypedDict, total=False):
    """HTTP contract for finding amplitude/strength metadata."""

    name: str | None
    value: float | None
    units: str | None
    definition: JsonSchemaValue


@with_config(_FORBID_EXTRA)
class FindingPayload(TypedDict, total=False):
    """Canonical shared contract for one serialized finding payload.

    Boundary serializers and HTTP models should import this TypedDict directly
    so future field changes have one source of truth. It intentionally includes
    a few presentation-oriented projections (``evidence_summary``,
    ``frequency_hz_or_order``, ``amplitude_metric``, and the action-defined
    ``confidence_level``) alongside the domain-owned finding data.
    """

    finding_id: Required[str]
    finding_key: str | None
    suspected_source: Required[str]
    confidence: Required[float | None]
    frequency_hz: float | None
    finding_kind: str | None
    severity: str | None
    matched_points: list[MatchedPoint]
    sensor_levels: list[SensorLevel]
    location_hotspot: LocationHotspotPayload | None
    strongest_location: str | None
    strongest_speed_band: str | None
    dominant_phase: str | None
    dominance_ratio: float | None
    weak_spatial_separation: bool | None
    diffuse_excitation: bool | None
    phase_evidence: PhaseEvidence | None
    evidence_metrics: FindingEvidenceMetrics | None
    ranking_score: float | None
    peak_classification: str | None
    signatures_observed: list[str]
    order: str | None
    evidence_summary: Required[str]
    frequency_hz_or_order: Required[float | str]
    amplitude_metric: Required[AmplitudeMetric]
    confidence_level: ConfidenceLevelValue | None


@with_config(_FORBID_EXTRA)
class RunSuitabilityCheck(TypedDict, total=False):
    """Typed HTTP contract for one run-suitability diagnostic check."""

    check_key: Required[str]
    state: Required[str]
    explanation: PayloadValue


@with_config(_IGNORE_EXTRA)
class SummaryWarningResponse(TypedDict, total=False):
    """Response body for a persisted summary warning before localization."""

    code: Required[str]
    severity: Required[Literal["warn", "error"]]
    applies_to: Required[str]
    title: Required[PayloadValue]
    detail: PayloadValue


@with_config(_IGNORE_EXTRA)
class PhaseTimelineEntryResponse(TypedDict):
    """Response body for one summarized phase-timeline interval."""

    phase: str
    start_t_s: float | None
    end_t_s: float | None
    speed_min_kmh: float | None
    speed_max_kmh: float | None
    has_fault_evidence: bool


@with_config(_IGNORE_EXTRA)
class PhaseSegmentSummaryResponse(TypedDict):
    """Typed HTTP contract for a summarized driving-phase segment."""

    phase: str
    start_idx: int
    end_idx: int
    start_t_s: float | None
    end_t_s: float | None
    speed_min_kmh: float | None
    speed_max_kmh: float | None
    sample_count: int


@with_config(_IGNORE_EXTRA)
class SpeedStatsResponse(TypedDict):
    """Response body for one summarized speed-profile snapshot."""

    min_kmh: float | None
    max_kmh: float | None
    mean_kmh: float | None
    stddev_kmh: float | None
    range_kmh: float | None
    steady_speed: bool
    sample_count: int


@with_config(_IGNORE_EXTRA)
class PhaseInfoResponse(TypedDict):
    """Response body for aggregate driving-phase coverage metrics."""

    phase_counts: dict[str, int]
    phase_pcts: dict[str, float]
    total_samples: int
    segment_count: int
    has_cruise: bool
    has_acceleration: bool
    cruise_pct: float
    idle_pct: float
    speed_unknown_pct: float


@with_config(_IGNORE_EXTRA)
class StrengthBucketDistributionResponse(TypedDict):
    """Response body for per-location strength-bucket coverage."""

    total: int
    counts: dict[str, int]
    percent_time_l0: float
    percent_time_l1: float
    percent_time_l2: float
    percent_time_l3: float
    percent_time_l4: float
    percent_time_l5: float


@with_config(_IGNORE_EXTRA)
class PhaseIntensityStatsResponse(TypedDict):
    """Response body for per-phase intensity aggregates at one location."""

    count: int
    mean_intensity_db: float | None
    max_intensity_db: float | None


@with_config(_IGNORE_EXTRA)
class LocationIntensitySummaryResponse(TypedDict, total=False):
    """Response body for one sensor-location intensity summary row."""

    location: Required[str]
    # Set only in the history insights response, for its heatmap; not stored.
    location_code: str | None
    partial_coverage: Required[bool]
    sample_count: Required[int]
    sample_coverage_ratio: Required[float]
    sample_coverage_warning: Required[bool]
    usable_sample_count: int | None
    usable_sample_coverage_ratio: float | None
    usable_sample_coverage_warning: bool | None
    mean_intensity_db: Required[float | None]
    p50_intensity_db: Required[float | None]
    p95_intensity_db: Required[float | None]
    max_intensity_db: Required[float | None]
    dropped_frames_delta: Required[float | None]
    queue_overflow_drops_delta: Required[float | None]
    strength_bucket_distribution: Required[StrengthBucketDistributionResponse]
    phase_intensity: dict[str, PhaseIntensityStatsResponse] | None


@with_config(_FORBID_EXTRA)
class SuspectedVibrationOriginPayload(TypedDict, total=False):
    """Typed HTTP contract for the serialized likely-origin payload."""

    location: str | None
    alternative_locations: list[str]
    suspected_source: str | None
    dominance_ratio: float | None
    weak_spatial_separation: bool | None
    speed_band: str | None
    dominant_phase: str | None
    explanation: PayloadValue


@with_config(_FORBID_EXTRA)
class AnalysisSummaryCoreResponse(TypedDict, total=False):
    """Canonical outward owner for summary core fields."""

    file_name: Required[str]
    run_id: Required[str]
    rows: Required[int]
    duration_s: Required[float]
    lang: Required[str]
    report_date: str | None
    start_time_utc: str | None
    end_time_utc: str | None
    sensor_model: str | None
    firmware_version: str | None
    raw_sample_rate_hz: Required[float | None]
    feature_interval_s: Required[float | None]
    fft_window_size_samples: int | None
    fft_window_type: str | None
    peak_picker_method: str | None
    accel_scale_g_per_lsb: Required[float | None]
    incomplete_for_order_analysis: Required[bool]
    metadata: Required[PayloadObject]
    speed_breakdown: Required[list[SpeedBreakdownRow]]
    phase_speed_breakdown: Required[list[PhaseSpeedBreakdownRow]]
    phase_segments: Required[list[PhaseSegmentSummaryResponse]]
    run_noise_baseline_db: Required[float | None]
    speed_breakdown_skipped_reason: Required[PayloadObject | None]
    findings: Required[list[FindingPayload]]
    top_causes: Required[list[FindingPayload]]
    most_likely_origin: Required[SuspectedVibrationOriginPayload]
    diagnosis: Required[DiagnosisPayload]
    phase_timeline: Required[list[PhaseTimelineEntryResponse]]
    speed_stats: Required[SpeedStatsResponse]
    speed_stats_by_phase: Required[dict[str, SpeedStatsResponse]]
    phase_info: Required[PhaseInfoResponse]
    sensor_locations: Required[list[str]]
    sensor_count_used: Required[int]
    sensor_intensity_by_location: Required[list[LocationIntensitySummaryResponse]]
    run_suitability: Required[list[RunSuitabilityCheck]]
    analysis_metadata: AnalysisMetadataPayload


@with_config(_FORBID_EXTRA)
class AnalysisSummary(AnalysisSummaryCoreResponse):
    """Persisted analysis summary (``runs.analysis_json``) and its HTTP response schema."""

    warnings: Required[list[SummaryWarningResponse]]
