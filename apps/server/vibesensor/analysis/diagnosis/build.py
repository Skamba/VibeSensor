"""Build the persisted diagnosis block: the orchestrator over the package's rules."""

from __future__ import annotations

from collections.abc import Collection
from typing import TYPE_CHECKING, cast

from vibesensor.analysis._reference_findings import SPEED_REFERENCE_FINDING_ID
from vibesensor.analysis._sensor_locations import location_labels
from vibesensor.analysis.diagnosis.alternatives import (
    alternative_for,
    engine_alias_gear,
    in_gear,
    on_road,
    road_alike,
    road_felt_away_from_engine,
    same_rhythm_source,
)
from vibesensor.analysis.diagnosis.amplitudes import (
    LocatedSamples,
    location_amplitudes,
    location_dominant,
    location_first_on_a_tie,
    location_floors,
    strongest_row_location,
    unexplained_vibration,
)
from vibesensor.analysis.diagnosis.charts import amplitude_vs_speed, spectrum_chart
from vibesensor.analysis.diagnosis.felt import felt_attribution, felt_payload
from vibesensor.analysis.diagnosis.order_evidence import (
    braked_in,
    braking_spans,
    matched_speed_range,
    order_hz_per_kmh,
    order_presence_ratio,
    peak_frequency_hz,
    reference_speed_kmh,
)
from vibesensor.analysis.diagnosis.order_rows import order_finding_rows
from vibesensor.analysis.diagnosis.references import (
    RunReferences,
    conditions_payload,
    run_references,
)
from vibesensor.analysis.diagnosis.source_checks import build_source_checks
from vibesensor.analysis.diagnosis.speed_dependence import (
    coast_down_speed_dependence,
    guided_phase_names,
    guided_steps_done,
)
from vibesensor.analysis.diagnosis.verdict import (
    CORNER_SOURCES,
    HEDGES,
    SENSOR_REASONS,
    at_most_moderate,
    contradicts_coast_test,
    is_faint,
    kept_weak_reasons,
    speed_span,
    verdict_of,
    weak_reasons_for,
)
from vibesensor.analysis.diagnosis.zones import driveline_parts, fault_zone, wheel_sensors
from vibesensor.analysis.orders.tracking import window_duration_s
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import ConfidenceLevel, DiagnosisVerdict, VibrationSource
from vibesensor.recording.sample_columns import SampleColumns
from vibesensor.summary.diagnosis_contracts import (
    DiagnosisPayload,
    OrderCodeValue,
    SpeedDependenceValue,
)

if TYPE_CHECKING:
    from vibesensor.analysis.drive_table import DriveTable
    from vibesensor.domain.test_run import TestRun
    from vibesensor.recording.run_schema import RunMetadata


__all__ = ["build_diagnosis"]


def build_diagnosis(
    *,
    test_run: TestRun,
    samples: SampleColumns,
    drive_table: DriveTable,
    metadata: RunMetadata,
    sensor_count: int,
    loose_locations: frozenset[str] = frozenset(),
) -> DiagnosisPayload:
    """Build the persisted diagnosis block for one analysed run.

    *drive_table* is *samples* as columns (``build_drive_table``).
    """
    # The top cause names the source and its confidence; the order shown (label,
    # amplitudes, frequency) is that source's dominant order, which workshops act on.
    top_cause = test_run.diagnosis_candidate
    verdict = verdict_of(top_cause)
    level = top_cause.confidence_level if top_cause is not None else None
    candidate = None if verdict is DiagnosisVerdict.NO_FAULT else test_run.diagnosis_order_finding
    located = LocatedSamples(samples, *location_labels(samples, metadata))
    floors = location_floors(located, drive_table)
    bin_hz = 1.0 / window_duration_s(metadata)
    braking = braking_spans(test_run)
    presence = order_presence_ratio(candidate, located, braking)
    refs = run_references(
        metadata,
        samples,
        drive_table,
        speed_missing=any(
            finding.finding_id == SPEED_REFERENCE_FINDING_ID for finding in test_run.findings
        ),
    )
    # The tapped guided steps the drive's speed shows were done (a typed-in
    # speed shows none); a coast-down that was not one decides nothing.
    guided_done = guided_steps_done(metadata.guided_phases, samples, braking, refs)
    # A hand-entered speed does not drop while coasting, so the coast-down
    # comparison cannot tell road speed from engine speed; an EV has no engine
    # and no neutral that decouples its motor. Brake judder stops whenever the
    # brakes are off, coasting in neutral included.
    speed_dependence = (
        None
        if refs.manual_speed
        or refs.electric
        or (candidate is not None and candidate.suspected_source is VibrationSource.BRAKES)
        else coast_down_speed_dependence(candidate, located, guided_done)
    )
    findings = test_run.findings
    # Road-speed orders the engine may have caused: never Strong unless the
    # neutral coast-down kept them going (measured RPM leaves none). Nor is an
    # engine order that turns at a road-speed order's rhythm in top gear, unless
    # the coast-down decided.
    engine_alike = frozenset(
        finding.finding_id
        for finding in findings
        if (speed_dependence != "vehicle_speed" and engine_alias_gear(finding, refs) is not None)
        or (speed_dependence is None and road_alike(finding, refs) is not None)
    )
    alias_gear = engine_alias_gear(candidate, refs)
    candidate, findings = _settled_by_coast_down(
        candidate, findings, refs, speed_dependence, alias_gear
    )
    alternative = None if speed_dependence is not None else alternative_for(candidate, refs)
    rows, basis = location_amplitudes(candidate, located, floors, braking, bin_hz)
    road = road_felt_away_from_engine(candidate, alternative, rows, findings)
    if road is not None:
        # The same peaks, felt strongest away from the engine (at the rear axle,
        # along the propshaft): the road-speed order is named first.
        candidate, alternative = road, alternative_for(road, refs)
        rows, basis = location_amplitudes(candidate, located, floors, braking, bin_hz)
        presence = order_presence_ratio(candidate, located, braking)
    location = candidate.strongest_location if candidate is not None else None
    if candidate is not None and candidate.location is not None:
        location = candidate.location.strongest_location or location
    rows = location_first_on_a_tie(rows, location)
    wheels = wheel_sensors(row["location"] for row in rows)
    zone = fault_zone(candidate, rows, refs, wheels) if candidate is not None else None
    weak_reasons = weak_reasons_for(
        candidate,
        presence,
        zone=zone,
        sensor_count=sensor_count,
        wheels=wheels,
        manual_speed=refs.manual_speed,
        loose=strongest_row_location(rows) in loose_locations,
    )
    if contradicts_coast_test(candidate, speed_dependence):
        verdict = DiagnosisVerdict.WEAK_EVIDENCE
        weak_reasons = ["coast_test_contradicts", *weak_reasons]
    if candidate is None:
        level = None
    elif verdict is DiagnosisVerdict.WEAK_EVIDENCE:
        level = ConfidenceLevel.WEAK
    elif level is not None and (
        candidate.finding_id in engine_alike
        or alternative is not None
        or _hedged(candidate, weak_reasons)
    ):
        level = at_most_moderate(level)
    weak_reasons = kept_weak_reasons(weak_reasons)
    hz_per_kmh = order_hz_per_kmh(candidate)
    reference_speed = reference_speed_kmh(candidate)
    speed_min, speed_max = matched_speed_range(candidate)
    spectrum_location = strongest_row_location(rows) or location
    source_checks = build_source_checks(
        candidate,
        findings,
        refs,
        speed_dependence,
        braked=braked_in(braking),
        same_rhythm=same_rhythm_source(candidate, alias_gear, alternative),
        no_fault=verdict is DiagnosisVerdict.NO_FAULT,
    )
    payload: DiagnosisPayload = {
        "verdict": verdict.value,
        "confidence_level": level.value if level is not None else None,
        "finding_id": candidate.finding_id if candidate is not None else None,
        "source": str(candidate.suspected_source) if candidate is not None else None,
        "location": location,
        "zone": zone,
        "order_code": (
            cast(OrderCodeValue, candidate.order_code)
            if candidate is not None and candidate.order_code is not None
            else None
        ),
        "frequency_hz": (
            hz_per_kmh * reference_speed
            if hz_per_kmh is not None and reference_speed is not None
            else peak_frequency_hz(candidate)
        ),
        "reference_speed_kmh": reference_speed,
        "speed_min_kmh": speed_min,
        "speed_max_kmh": speed_max,
        "speed_span": speed_span(speed_min, speed_max),
        "dominant_phase": candidate.dominant_phase if candidate is not None else None,
        "presence_ratio": presence,
        "weak_reasons": weak_reasons,
        "guided_phases": guided_phase_names(guided_done),
        "guided_phases_undetected": [
            name
            for name in guided_phase_names(metadata.guided_phases)
            if name not in guided_phase_names(guided_done)
        ],
        "speed_dependence": speed_dependence,
        "order_findings": order_finding_rows(
            candidate,
            level,
            # A no-fault run lists no order it found only faintly: the residual a
            # healthy car has is not a worksheet row at a level.
            [finding for finding in findings if not is_faint(finding)]
            if verdict is DiagnosisVerdict.NO_FAULT
            else findings,
            located,
            braking,
            engine_alike,
        ),
        "amplitude_basis": basis,
        "location_amplitudes": rows,
        "location_dominant": location_dominant(rows),
        "unexplained_vibration": (
            unexplained_vibration(located, drive_table, bin_hz)
            if verdict is DiagnosisVerdict.NO_FAULT and basis == "overall"
            else None
        ),
        "amplitude_vs_speed": amplitude_vs_speed(candidate, bin_hz),
        "spectrum": spectrum_chart(
            located,
            drive_table,
            bin_hz,
            location=spectrum_location,
            centre_speed_kmh=reference_speed,
            refs=refs,
        ),
        "source_checks": source_checks,
        "conditions": conditions_payload(refs),
        "driveline_parts": driveline_parts(candidate, zone, refs),
        "felt": felt_payload(
            test_run,
            findings,
            bin_hz,
            felt_attribution(candidate, findings, refs, source_checks),
            no_fault=verdict is DiagnosisVerdict.NO_FAULT,
        ),
    }
    if alternative is not None and verdict is not DiagnosisVerdict.NO_FAULT:
        payload["alternative"] = alternative
    return payload


def _settled_by_coast_down(
    candidate: Finding | None,
    findings: tuple[Finding, ...],
    refs: RunReferences,
    speed_dependence: SpeedDependenceValue | None,
    alias_gear: float | None,
) -> tuple[Finding | None, tuple[Finding, ...]]:
    """The candidate and findings, of the source the neutral coast-down showed.

    It says engine: a road-speed order is the engine's in the gear that puts it
    there (*alias_gear*). It says road speed: an engine order is the road-speed
    order it turns with in top gear.
    """
    if candidate is None:
        return candidate, findings
    if speed_dependence == "engine_speed" and alias_gear is not None:
        source = candidate.suspected_source
        return in_gear(candidate, refs, alias_gear), tuple(
            in_gear(finding, refs, alias_gear) if finding.suspected_source is source else finding
            for finding in findings
        )
    if speed_dependence == "vehicle_speed" and road_alike(candidate, refs) is not None:
        return on_road(candidate, refs), tuple(on_road(finding, refs) for finding in findings)
    return candidate, findings


def _hedged(candidate: Finding, weak_reasons: Collection[str]) -> bool:
    """Whether a reason keeps the diagnosis from being Strong."""
    return not HEDGES.isdisjoint(weak_reasons) or (
        candidate.suspected_source in CORNER_SOURCES and not SENSOR_REASONS.isdisjoint(weak_reasons)
    )
