"""Build the stored analysis of a completed recording run."""

from __future__ import annotations

from collections import Counter
from math import ceil

from vibesensor.analysis.post_analysis_input import PostAnalysisRunInput
from vibesensor.analysis.post_analysis_loader import LoadedPostAnalysisRun
from vibesensor.analysis.run_analysis import analyze_run
from vibesensor.analysis.run_suitability import suitability_check, with_incomplete_raw_replay
from vibesensor.analysis.summary_payload import analysis_result_to_summary
from vibesensor.common.json_utils import i18n_ref
from vibesensor.recording.raw_capture import RawCaptureManifest
from vibesensor.recording.run_schema import RunMetadata, RunRawCaptureFinalize
from vibesensor.recording.sample_columns import SampleColumns
from vibesensor.summary.analysis_metadata import (
    AnalysisMetadataPayload,
    SensorMountProfilePayload,
    report_analysis_metadata_from_mapping,
)
from vibesensor.summary.contracts import RunSuitabilityCheck, SummaryWarningResponse
from vibesensor.summary.fallback_reasons import derive_report_fallback_reasons
from vibesensor.summary.persisted_analysis import PersistedAnalysis
from vibesensor.summary.run_context_warning import (
    WARNING_CODE_RAW_CAPTURE_FINALIZE_DEGRADED,
    WARNING_CODE_RAW_REPLAY_COVERAGE_INCOMPLETE,
    WARNING_CODE_RECORDING_INTERRUPTED,
    WARNING_CODE_SPEED_MISSING,
    WARNING_CODE_VEHICLE_CONTEXT_ALIGNMENT_INCOMPLETE,
    run_context_warning,
)

_MIN_POST_ANALYSIS_DURATION_S = 1.0
# The fewest rows of a run whose duration nothing tells.
_MIN_UNTIMED_ROWS = 2
# A live speed missing for at least this share of the recording is worth a warning.
_SPEED_MISSING_WARN_SHARE = 0.05
_LIVE_SPEED_SOURCE_NAMES = {"gps": "GPS", "obd2": "OBD-II"}


def build_post_analysis_summary(run_input: PostAnalysisRunInput) -> PersistedAnalysis:
    """Analyse one run and add how its data were read: metadata, warnings and checks."""
    run = run_input.run
    summary = analysis_result_to_summary(
        analyze_run(
            run.metadata,
            run.samples,
            run_input.peaks,
            window_means=run_input.window_means,
            lang=run.language,
        )
    )
    summary["analysis_metadata"] = _analysis_metadata(run_input)
    summary["warnings"] += [
        *run_input.raw_replay_warnings,
        *_recording_warnings(run.metadata),
        *_vehicle_context_warnings(run.samples, summary["duration_s"]),
    ]
    summary["run_suitability"] = _run_suitability(run_input, summary["run_suitability"])
    # Built here and held nowhere else: no copy needed (a deep copy of a long
    # drive's summary takes seconds on the Pi).
    return PersistedAnalysis(payload=summary)


def _analysis_metadata(run_input: PostAnalysisRunInput) -> AnalysisMetadataPayload:
    """How the post-analysis read the run; a key without a value is left out."""
    run = run_input.run
    context = run.metadata
    metadata: AnalysisMetadataPayload = {
        "analyzed_sample_count": len(run.samples),
        "total_sample_count": run.total_summary_row_count,
        "sampling_method": run.sampling.method,
        **run_input.raw_replay_metadata,
    }
    if (finalize := context.raw_capture_finalize) is not None:
        metadata["raw_capture_finalize_status"] = finalize.status
        if finalize.queue_depth is not None:
            metadata["raw_capture_finalize_queue_depth"] = finalize.queue_depth
        if finalize.error_summary is not None:
            metadata["raw_capture_finalize_error_summary"] = finalize.error_summary
    if context.strength_algorithm_version is not None:
        metadata["strength_algorithm_version"] = context.strength_algorithm_version
    if context.peak_detector_version is not None:
        metadata["peak_detector_version"] = context.peak_detector_version
    if context.calibration_profile_id is not None:
        metadata["calibration_profile_id"] = context.calibration_profile_id
    if context.vehicle_baseline_profile_id is not None:
        metadata["vehicle_baseline_profile_id"] = context.vehicle_baseline_profile_id
    if mount_profiles := _sensor_mount_profiles(context):
        metadata["sensor_mount_profiles"] = mount_profiles
    if run.summary_duration_s is not None:
        metadata["summary_duration_s"] = round(run.summary_duration_s, 3)
    shortest = _shortest_raw_sensor(run.raw_capture_manifest)
    if shortest is not None:
        sample_count, duration_s = shortest
        metadata["raw_min_sensor_sample_count"] = sample_count
        metadata["raw_min_sensor_duration_s"] = round(duration_s, 3)
    unaligned_speeds, unaligned_rpms = _unaligned_sample_counts(run.samples)
    metadata["vehicle_context_unaligned_speed_sample_count"] = unaligned_speeds.total()
    metadata["vehicle_context_unaligned_rpm_sample_count"] = unaligned_rpms
    if run.sampling.method != "full":
        metadata["sampling_base_stride"] = run.sampling.stride
        metadata["sampling_evenly_spaced_sample_count"] = run.sampling.evenly_spaced_count
        metadata["sampling_event_sample_count"] = run.sampling.event_count
    fallback_reasons = derive_report_fallback_reasons(
        report_analysis_metadata_from_mapping(metadata)
    )
    if fallback_reasons:
        metadata["fallback_reasons"] = list(fallback_reasons)
    return metadata


def _sensor_mount_profiles(context: RunMetadata) -> list[SensorMountProfilePayload]:
    profiles: list[SensorMountProfilePayload] = []
    for snapshot in context.sensor_snapshots:
        profile: SensorMountProfilePayload = {"sensor_id": snapshot.sensor_id}
        if snapshot.location_code:
            profile["mount_location"] = snapshot.location_code
        if snapshot.mount_orientation is not None:
            profile["mount_orientation"] = snapshot.mount_orientation
        if len(profile) > 1:
            profiles.append(profile)
    return profiles


def _shortest_raw_sensor(manifest: RawCaptureManifest | None) -> tuple[int, float] | None:
    """The fewest samples and the shortest duration (s) any sensor's raw capture holds."""
    sensors = [
        (sensor.sample_count, sensor.sample_count / sensor.sample_rate_hz)
        for sensor in (manifest.sensors if manifest is not None else ())
        if sensor.sample_rate_hz > 0
    ]
    if not sensors:
        return None
    return min(count for count, _ in sensors), min(duration_s for _, duration_s in sensors)


def _unaligned_sample_counts(samples: SampleColumns) -> tuple[Counter[str], int]:
    """The samples without a live speed by the source that missed, and those without a live RPM.

    A row whose analysis window had no live speed is ``<source>_unaligned``: the
    recording stores no speed there (never the typed-in fallback), so the
    order analysis leaves it out.
    """
    speeds: Counter[str] = Counter()
    for code in samples.speed_source_of.tolist():
        source = samples.speed_sources[code]
        if source.endswith("_unaligned"):
            speeds[source.removesuffix("_unaligned")] += 1
    rpms = sum(
        samples.engine_rpm_sources[code] == "context_unaligned"
        for code in samples.engine_rpm_source_of.tolist()
    )
    return speeds, rpms


def _recording_warnings(context: RunMetadata) -> list[SummaryWarningResponse]:
    """A recording cut off before Stop, and raw data that were not all written."""
    warnings: list[SummaryWarningResponse] = []
    if context.interrupted:
        warnings.append(
            run_context_warning(
                WARNING_CODE_RECORDING_INTERRUPTED, "RECORDING_INTERRUPTED", applies_to="recording"
            )
        )
    finalize = context.raw_capture_finalize
    if finalize is not None and finalize.degraded:
        warnings.append(_raw_capture_finalize_warning(finalize))
    return warnings


def _raw_capture_finalize_warning(finalize: RunRawCaptureFinalize) -> SummaryWarningResponse:
    return run_context_warning(
        WARNING_CODE_RAW_CAPTURE_FINALIZE_DEGRADED,
        f"RAW_CAPTURE_FINALIZE_{finalize.status.upper()}",
        applies_to="raw_capture",
        # Each way to fail has its own detail; the title is the same for all.
        title=i18n_ref("RUN_CONTEXT_WARNING_RAW_CAPTURE_FINALIZE_TITLE"),
        detail={
            "queue_depth": (
                str(finalize.queue_depth) if finalize.queue_depth is not None else "unknown"
            ),
            "error_summary": finalize.error_summary or "not reported",
        },
    )


def _vehicle_context_warnings(
    samples: SampleColumns, duration_s: float
) -> list[SummaryWarningResponse]:
    """How long the live speed (GPS or OBD-II) was missing, else that some samples lack it.

    Rows are evenly spaced in time, so their share is the share of the recording.
    """
    speeds, rpms = _unaligned_sample_counts(samples)
    share = speeds.total() / len(samples)
    if duration_s > 0 and share >= _SPEED_MISSING_WARN_SHARE:
        source = speeds.most_common(1)[0][0]
        # It states the gap in the driver's terms; the alignment warning would repeat it.
        return [
            run_context_warning(
                WARNING_CODE_SPEED_MISSING,
                "SPEED_MISSING",
                applies_to="order_analysis",
                title={
                    "source": _LIVE_SPEED_SOURCE_NAMES.get(source, source),
                    "seconds": f"{share * duration_s:.0f}",
                },
                detail={"percent": f"{share * 100.0:.0f}"},
            )
        ]
    if not speeds and not rpms:
        return []
    return [
        run_context_warning(
            WARNING_CODE_VEHICLE_CONTEXT_ALIGNMENT_INCOMPLETE,
            "VEHICLE_CONTEXT_ALIGNMENT",
            applies_to="order_analysis",
            detail={"speed_samples": str(speeds.total()), "rpm_samples": str(rpms)},
        )
    ]


def _run_suitability(
    run_input: PostAnalysisRunInput, checks: list[RunSuitabilityCheck]
) -> list[RunSuitabilityCheck]:
    """*checks* with what the raw replay, the run's length and the sampling add to them."""
    replay = run_input.raw_replay_metadata
    if any(
        warning["code"] == WARNING_CODE_RAW_REPLAY_COVERAGE_INCOMPLETE
        for warning in run_input.raw_replay_warnings
    ):
        checks = with_incomplete_raw_replay(
            checks,
            partial=replay["raw_replay_partial_window_count"],
            missing=replay["raw_replay_missing_window_count"],
            gaps=replay["raw_replay_gap_count"],
            overlaps=replay["raw_replay_overlap_count"],
        )
    run = run_input.run
    short_run = _short_run_check(run, raw_available=replay["raw_capture_available"])
    if short_run is not None:
        checks = [*checks, short_run]
    if run.sampling.method != "full":
        checks = [
            *checks,
            suitability_check(
                "SUITABILITY_CHECK_ANALYSIS_SAMPLING",
                i18n_ref(
                    "SUITABILITY_ANALYSIS_SAMPLING_STRIDE_WARNING", stride=str(run.sampling.stride)
                ),
            ),
        ]
    return checks


def _short_run_check(
    run: LoadedPostAnalysisRun, *, raw_available: bool
) -> RunSuitabilityCheck | None:
    """A warning for a run under a second, by the best measure of its length there is."""
    shortest = _shortest_raw_sensor(run.raw_capture_manifest) if raw_available else None
    if shortest is not None:
        sample_count, duration_s = shortest
        if duration_s >= _MIN_POST_ANALYSIS_DURATION_S:
            return None
        explanation = i18n_ref(
            "SUITABILITY_RAW_SAMPLE_DURATION_WARNING",
            raw_samples=sample_count,
            required_raw_samples=max(
                1, ceil((run.metadata.raw_sample_rate_hz or 0) * _MIN_POST_ANALYSIS_DURATION_S)
            ),
        )
    elif run.summary_duration_s is not None:
        if run.summary_duration_s >= _MIN_POST_ANALYSIS_DURATION_S:
            return None
        explanation = i18n_ref("SUITABILITY_RUN_DURATION_WARNING")
    else:
        # No row has a time, and the run does not say how far apart its rows are.
        if run.total_summary_row_count >= _MIN_UNTIMED_ROWS:
            return None
        explanation = i18n_ref(
            "SUITABILITY_SUMMARY_ROW_COUNT_WARNING",
            summary_rows=run.total_summary_row_count,
            required_summary_rows=_MIN_UNTIMED_ROWS,
        )
    return suitability_check("SUITABILITY_CHECK_RUN_DURATION", explanation)
