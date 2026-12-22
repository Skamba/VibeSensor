"""How well the raw capture covered a run: the stored ``raw_*`` metadata and its warnings."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from enum import StrEnum

from vibesensor.recording.raw_capture import RawCaptureLossStats, RawRunCapture
from vibesensor.recording.raw_capture_quality import assess_raw_capture_loss_policy
from vibesensor.recording.raw_capture_timeline import (
    RawSensorTimeline,
    raw_timeline_has_unverified_sync,
    raw_timeline_is_legacy,
)
from vibesensor.summary.analysis_metadata import AnalysisMetadataPayload
from vibesensor.summary.contracts import SummaryWarningResponse
from vibesensor.summary.run_context_warning import (
    WARNING_CODE_RAW_CAPTURE_LOSS_POLICY,
    WARNING_CODE_RAW_REPLAY_COVERAGE_INCOMPLETE,
    WARNING_CODE_RAW_REPLAY_DROPPED_CHUNKS,
    WARNING_CODE_RAW_REPLAY_FFT_UNUSABLE,
    WARNING_CODE_RAW_REPLAY_LEGACY_FALLBACK,
    WARNING_CODE_RAW_REPLAY_SYNC_UNVERIFIED,
    WARNING_CODE_RAW_REPLAY_TIMING_FALLBACK,
    run_context_warning,
)


class WindowOutcome(StrEnum):
    """What the replay found of a sample's raw window.

    Every window is ``COMPLETE``, ``PARTIAL`` or ``MISSING``; the others are
    counted on top.
    """

    COMPLETE = "complete"
    PARTIAL = "partial"
    MISSING = "missing"
    RATE_MISMATCH = "rate_mismatch"
    TIMING_FALLBACK = "timing_fallback"
    NO_FFT_BINS = "no_fft_bins"


def raw_replay_metadata(
    *,
    outcomes: Counter[WindowOutcome],
    window_count: int,
    raw_capture: RawRunCapture | None,
    timelines: Sequence[RawSensorTimeline],
) -> AnalysisMetadataPayload:
    """The ``raw_*`` keys of the stored analysis metadata.

    *timelines* are the replayed sensors', in the capture's sensor order; none
    when the run could not be replayed.
    """
    raw_backed = outcomes[WindowOutcome.COMPLETE] - outcomes[WindowOutcome.NO_FFT_BINS]
    sync_states = Counter(
        timeline.clock_sync.proof_state for timeline in timelines if timeline.clock_sync is not None
    )
    manifest = raw_capture.manifest if raw_capture is not None else None
    losses = manifest.losses if manifest is not None else RawCaptureLossStats()
    loss_policy = assess_raw_capture_loss_policy(manifest)
    metadata: AnalysisMetadataPayload = {
        "raw_capture_available": raw_capture is not None,
        "raw_backed_sample_count": raw_backed,
        "raw_capture_mode": "summary_only",
        "raw_replay_window_count": window_count,
        "raw_replay_complete_window_count": outcomes[WindowOutcome.COMPLETE],
        "raw_replay_partial_window_count": outcomes[WindowOutcome.PARTIAL],
        "raw_replay_missing_window_count": outcomes[WindowOutcome.MISSING],
        "raw_replay_gap_count": sum(len(timeline.gap_intervals) for timeline in timelines),
        "raw_replay_overlap_count": sum(len(timeline.overlap_intervals) for timeline in timelines),
        "raw_replay_dropped_chunk_count": manifest.total_dropped_chunk_count if manifest else 0,
        "raw_replay_late_packet_chunk_count": (
            manifest.total_late_packet_chunk_count if manifest else 0
        ),
        "raw_replay_udp_ingest_queue_drop_count": losses.udp_ingest_queue_drop_count,
        "raw_replay_queue_overflow_chunk_count": losses.queue_overflow_chunk_count,
        "raw_replay_invalid_chunk_count": losses.invalid_chunk_count,
        "raw_replay_write_error_chunk_count": losses.write_error_chunk_count,
        "raw_capture_loss_policy_severity": loss_policy.severity,
        "raw_capture_loss_policy_reason": loss_policy.reason if manifest else "raw_capture_loss_ok",
        "raw_capture_loss_policy_max_sensor_drop_ratio": loss_policy.max_sensor_drop_ratio,
        "raw_capture_loss_policy_max_events_per_minute": (
            loss_policy.max_sensor_loss_events_per_minute
        ),
        "raw_replay_timing_fallback_count": outcomes[WindowOutcome.TIMING_FALLBACK],
        "raw_replay_sample_rate_mismatch_count": outcomes[WindowOutcome.RATE_MISMATCH],
        "raw_replay_fft_unusable_window_count": outcomes[WindowOutcome.NO_FFT_BINS],
        "raw_replay_sample_rate_unverified_sensor_count": (
            sum(sensor.manifest.sample_rate_unverified for sensor in raw_capture.sensors)
            if raw_capture is not None and timelines
            else 0
        ),
        "raw_replay_unanchored_sensor_count": sum(not timeline.anchored for timeline in timelines),
        "raw_replay_legacy_sensor_count": sum(map(raw_timeline_is_legacy, timelines)),
        "raw_replay_sync_unverified_sensor_count": sum(
            map(raw_timeline_has_unverified_sync, timelines)
        ),
        "raw_replay_stale_sync_sensor_count": sync_states["stale_sync"],
        "raw_replay_high_rtt_sensor_count": sync_states["high_rtt"],
        "raw_replay_timing_unreliable_sensor_count": sync_states["timing_unreliable"],
        "raw_replay_confidence": "unavailable" if raw_capture is None else "fallback",
    }
    if raw_backed > 0:
        flawless = raw_backed == window_count and not any(
            (
                metadata["raw_replay_gap_count"],
                metadata["raw_replay_overlap_count"],
                metadata["raw_replay_dropped_chunk_count"],
                metadata["raw_replay_late_packet_chunk_count"],
                metadata["raw_replay_sample_rate_mismatch_count"],
                metadata["raw_replay_sample_rate_unverified_sensor_count"],
                metadata["raw_replay_sync_unverified_sensor_count"],
                metadata["raw_replay_unanchored_sensor_count"],
            )
        )
        metadata["raw_replay_confidence"] = "full" if flawless else "partial"
        metadata["raw_capture_mode"] = "raw_backed" if flawless else "partial_raw_backed"
    return metadata


def raw_replay_warnings(
    metadata: AnalysisMetadataPayload, raw_capture: RawRunCapture | None
) -> list[SummaryWarningResponse]:
    """What the user should know about the raw replay *metadata* describes."""
    if raw_capture is None:
        return []
    warnings: list[SummaryWarningResponse] = []

    def warn(code: str, text_key: str, **detail: int) -> None:
        warnings.append(
            run_context_warning(
                code,
                text_key,
                applies_to="raw_replay",
                detail={name: str(count) for name, count in detail.items()},
            )
        )

    if metadata["raw_replay_legacy_sensor_count"]:
        warn(WARNING_CODE_RAW_REPLAY_LEGACY_FALLBACK, "RAW_REPLAY_LEGACY")
        if not metadata["raw_backed_sample_count"]:
            return warnings
    if unverified := metadata["raw_replay_sync_unverified_sensor_count"]:
        stale = metadata["raw_replay_stale_sync_sensor_count"]
        high_rtt = metadata["raw_replay_high_rtt_sensor_count"]
        timing = metadata["raw_replay_timing_unreliable_sensor_count"]
        warn(
            WARNING_CODE_RAW_REPLAY_SYNC_UNVERIFIED,
            "RAW_REPLAY_SYNC_UNVERIFIED",
            sensors=unverified,
            missing_sync=max(0, unverified - stale - high_rtt - timing),
            stale=stale,
            high_rtt=high_rtt,
            timing=timing,
        )
    if count := metadata["raw_replay_timing_fallback_count"]:
        warn(WARNING_CODE_RAW_REPLAY_TIMING_FALLBACK, "RAW_REPLAY_TIMING_FALLBACK", count=count)
    if count := metadata["raw_replay_fft_unusable_window_count"]:
        warn(WARNING_CODE_RAW_REPLAY_FFT_UNUSABLE, "RAW_REPLAY_FFT_UNUSABLE", count=count)
    dropped = metadata["raw_replay_dropped_chunk_count"]
    late = metadata["raw_replay_late_packet_chunk_count"]
    if dropped or late:
        warn(
            WARNING_CODE_RAW_REPLAY_DROPPED_CHUNKS,
            "RAW_REPLAY_DROPPED_CHUNKS",
            count=dropped + late,
            late=late,
            udp_ingest=metadata["raw_replay_udp_ingest_queue_drop_count"],
            queue_overflow=metadata["raw_replay_queue_overflow_chunk_count"],
            invalid=metadata["raw_replay_invalid_chunk_count"],
            write_errors=metadata["raw_replay_write_error_chunk_count"],
        )
    loss_policy = assess_raw_capture_loss_policy(raw_capture.manifest)
    if loss_policy.severity in {"degraded", "fatal"}:
        warnings.append(
            run_context_warning(
                WARNING_CODE_RAW_CAPTURE_LOSS_POLICY,
                "RAW_CAPTURE_LOSS_POLICY",
                severity="error" if loss_policy.severity == "fatal" else "warn",
                applies_to="raw_capture",
                detail={
                    "severity": loss_policy.severity,
                    "reason": loss_policy.reason,
                    "sensors": str(loss_policy.affected_sensor_count),
                    "queue_overflow": str(metadata["raw_replay_queue_overflow_chunk_count"]),
                    "dropped": str(dropped),
                    "max_drop_percent": f"{loss_policy.max_sensor_drop_ratio * 100.0:.2f}",
                    "max_events_per_minute": (
                        f"{loss_policy.max_sensor_loss_events_per_minute:.2f}"
                    ),
                },
            )
        )
    incomplete = {
        "partial": metadata["raw_replay_partial_window_count"],
        "missing": metadata["raw_replay_missing_window_count"],
        "gaps": metadata["raw_replay_gap_count"],
        "overlaps": metadata["raw_replay_overlap_count"],
        "mismatches": metadata["raw_replay_sample_rate_mismatch_count"],
        "unverified_rates": metadata["raw_replay_sample_rate_unverified_sensor_count"],
    }
    if any(incomplete.values()):
        warn(WARNING_CODE_RAW_REPLAY_COVERAGE_INCOMPLETE, "RAW_REPLAY_INCOMPLETE", **incomplete)
    return warnings
