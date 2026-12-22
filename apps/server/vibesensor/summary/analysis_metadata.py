"""The persisted ``analysis_metadata`` block."""

from __future__ import annotations

from typing import Required, TypedDict

from pydantic import ConfigDict, with_config

__all__ = [
    "AnalysisMetadataPayload",
    "SensorMountProfilePayload",
]

# Unknown keys are ignored, so analyses stored by other versions keep validating.
_IGNORE_EXTRA = ConfigDict(extra="ignore")


@with_config(_IGNORE_EXTRA)
class SensorMountProfilePayload(TypedDict, total=False):
    """Where and how one sensor of the run was mounted."""

    sensor_id: Required[str]
    mount_location: str
    mount_orientation: str


@with_config(_IGNORE_EXTRA)
class AnalysisMetadataPayload(TypedDict, total=False):
    """The persisted ``analysis_metadata`` block: how the post-analysis ran.

    Counts are in samples (one stored summary row is one sample). The
    ``sampling_*`` keys past ``sampling_method`` are present only when the
    analysis did not read every sample.
    """

    analyzed_sample_count: int
    total_sample_count: int
    sampling_method: str
    sampling_base_stride: int
    sampling_evenly_spaced_sample_count: int
    sampling_event_sample_count: int
    summary_duration_s: float
    raw_capture_available: bool
    raw_capture_mode: str
    raw_backed_sample_count: int
    raw_min_sensor_sample_count: int
    raw_min_sensor_duration_s: float
    raw_capture_finalize_status: str
    raw_capture_finalize_queue_depth: int
    raw_capture_finalize_error_summary: str
    raw_capture_loss_policy_severity: str
    raw_capture_loss_policy_reason: str
    raw_capture_loss_policy_max_sensor_drop_ratio: float
    raw_capture_loss_policy_max_events_per_minute: float
    raw_replay_confidence: str
    raw_replay_window_count: int
    raw_replay_complete_window_count: int
    raw_replay_partial_window_count: int
    raw_replay_missing_window_count: int
    raw_replay_gap_count: int
    raw_replay_overlap_count: int
    raw_replay_dropped_chunk_count: int
    raw_replay_late_packet_chunk_count: int
    raw_replay_udp_ingest_queue_drop_count: int
    raw_replay_queue_overflow_chunk_count: int
    raw_replay_invalid_chunk_count: int
    raw_replay_write_error_chunk_count: int
    raw_replay_timing_fallback_count: int
    raw_replay_sample_rate_mismatch_count: int
    raw_replay_fft_unusable_window_count: int
    raw_replay_sample_rate_unverified_sensor_count: int
    raw_replay_unanchored_sensor_count: int
    raw_replay_legacy_sensor_count: int
    raw_replay_sync_unverified_sensor_count: int
    raw_replay_stale_sync_sensor_count: int
    raw_replay_high_rtt_sensor_count: int
    raw_replay_timing_unreliable_sensor_count: int
    vehicle_context_unaligned_speed_sample_count: int
    vehicle_context_unaligned_rpm_sample_count: int
    strength_algorithm_version: str
    peak_detector_version: str
    calibration_profile_id: str
    vehicle_baseline_profile_id: str
    sensor_mount_profiles: list[SensorMountProfilePayload]
    fallback_reasons: list[str]
