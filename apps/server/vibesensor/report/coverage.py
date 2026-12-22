"""What a run without a fault covered and what it left open."""

from __future__ import annotations

from vibesensor.report.source_checks import check_text
from vibesensor.report.wording import Wording
from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.diagnosis_contracts import DiagnosisPayload, UnexplainedVibration
from vibesensor.summary.run_context_warning import WARNING_CODE_SPEED_MISSING

__all__ = ["found_nothing", "no_fault_coverage", "unexplained_vibration"]

# A drive that stayed outside these speeds left some of the usual range untested.
_COVERED_FROM_KMH = 30.0
_COVERED_TO_KMH = 120.0


def no_fault_coverage(
    words: Wording, analysis: AnalysisSummary
) -> tuple[str, str, tuple[str, ...]]:
    """A no-fault run's verdict sentence, what it covered, and what it did not.

    The sentence names only the sources this run could check (hedged when the
    check rests on an estimate) and says which it could not; "Not covered" gives
    each untested or estimate-based source with how to close the gap, then the
    speeds and driving the run left out.
    """
    diagnosis = analysis["diagnosis"]
    checked, not_checked, gaps = _source_coverage(words, diagnosis)
    phases = analysis["phase_info"]["phase_pcts"]
    driven = [phase for phase, share in phases.items() if share >= 1.0 and phase != "speed_unknown"]
    gaps += _driving_gaps(words, analysis, driven)
    gaps.append(words.t("NOT_COVERED_NEVER", items=words.join(_never_analysed(words, diagnosis))))
    return (
        _verdict_sentences(words, diagnosis, checked, not_checked),
        _covered(words, analysis, driven),
        tuple(f"{gap[:1].upper()}{gap[1:]}" for gap in gaps),
    )


def _source_coverage(
    words: Wording, diagnosis: DiagnosisPayload
) -> tuple[list[str], list[str], list[str]]:
    """The sources the run checked, those it could not, and the gap each check leaves."""
    checked: list[str] = []
    not_checked: list[str] = []
    gaps: list[str] = []
    for check in diagnosis["source_checks"]:
        key = words.source_key(check["source"])
        # A source the car does not have (an EV's engine) is neither checked nor a gap.
        if key is None or check["status"] == "not_applicable":
            continue
        name = words.t(f"SOURCE_{key}_NOUN")
        reason = check["reason"] or ""
        if check["status"] == "not_testable":
            not_checked.append(name)
            detail = check_text(words, "COULDNT_TEST", key, reason)
        elif check["status"] == "ruled_out_estimated":
            hedge = check_text(words, "CHECKED_HEDGE", key, reason)
            checked.append(words.t("CHECKED_HEDGED", source=name, hedge=hedge))
            detail = check_text(words, "CHECKED_LIMITED", key, reason)
        else:
            if reason == "faint_only":
                # Found, but only at a healthy car's level: checked, and says so.
                hedge = words.t("CHECKED_HEDGE_FAINT_ONLY")
                name = words.t("CHECKED_HEDGED", source=name, hedge=hedge)
            checked.append(name)
            continue
        gaps.append(words.t("NOT_COVERED_SOURCE", source=words.t(f"SOURCE_{key}"), detail=detail))
    return checked, not_checked, gaps


def _verdict_sentences(
    words: Wording, diagnosis: DiagnosisPayload, checked: list[str], not_checked: list[str]
) -> str:
    unexplained = unexplained_vibration(diagnosis)
    if unexplained is not None:
        sentences = [
            words.t(
                "VERDICT_UNEXPLAINED_BODY",
                amplitude=words.mg(unexplained["amplitude_mg"]),
                location=words.location(unexplained["location"]),
            )
        ]
        if checked:
            sentences.append(words.t("VERDICT_UNEXPLAINED_CHECKED", checked=words.join(checked)))
    elif checked:
        sentences = [words.t("VERDICT_NO_FAULT_BODY", checked=words.join(checked))]
    else:
        nothing_checked = "VERDICT_NO_FAULT_BODY_NOTHING_CHECKED"
        return words.t(f"{nothing_checked}_EV" if words.electric else nothing_checked)
    if not_checked:
        sentences.append(words.t("VERDICT_NO_FAULT_NOT_CHECKED", sources=words.join(not_checked)))
    return " ".join(sentences)


def _covered(words: Wording, analysis: AnalysisSummary, driven: list[str]) -> str:
    """The speeds, driving phases, and sensor locations the run covered."""
    speeds = analysis["speed_stats"]
    low, high = speeds["min_kmh"], speeds["max_kmh"]
    rows = analysis["diagnosis"]["location_amplitudes"]
    sensors = ", ".join(words.location(row["location"]) for row in rows) or words.t("VALUE_UNKNOWN")
    if low is None or high is None:
        return words.t("COVERED_BODY_NO_SPEED", locations=sensors)
    speed_range = words.speed_range(low, high)
    if not driven:
        # Live speed for only a moment: a speed range but no driving phase to name.
        return words.t("COVERED_BODY_NO_PHASES", speeds=speed_range, locations=sensors)
    phases = ", ".join(words.phase(phase) for phase in driven)
    return words.t("COVERED_BODY", speeds=speed_range, phases=phases, locations=sensors)


def _driving_gaps(words: Wording, analysis: AnalysisSummary, driven: list[str]) -> list[str]:
    """The time without live speed, then the speeds and phases the run left out."""
    speed_gap = _speed_missing_gap(words, analysis)
    gaps = [speed_gap] if speed_gap is not None else []
    speeds = analysis["speed_stats"]
    low, high = speeds["min_kmh"], speeds["max_kmh"]
    if low is not None and low > _COVERED_FROM_KMH:
        gaps.append(words.t("NOT_COVERED_BELOW", speed=words.speed(low)))
    if high is not None and high < _COVERED_TO_KMH:
        gaps.append(words.t("NOT_COVERED_ABOVE", speed=words.speed(high)))
    if "cruise" not in driven:
        gaps.append(words.t("NOT_COVERED_CRUISE"))
    # Braking is not coasting, nor the other way round: the brakes check says
    # whether the drive braked.
    if not {"deceleration", "coast_down"} & set(driven):
        gaps.append(words.t("NOT_COVERED_COAST"))
    return gaps


def _speed_missing_gap(words: Wording, analysis: AnalysisSummary) -> str | None:
    """How long the run had no live speed, from its ``speed_missing`` warning."""
    for warning in analysis["warnings"]:
        title = warning["title"]
        if warning["code"] == WARNING_CODE_SPEED_MISSING and isinstance(title, dict):
            return words.t(
                "NOT_COVERED_SPEED_MISSING",
                seconds=str(title.get("seconds", "?")),
                source=str(title.get("source", "?")),
            )
    return None


def _never_analysed(words: Wording, diagnosis: DiagnosisPayload) -> list[str]:
    """Vibrations no run checks: no order covers them, whatever was driven.

    The analysis tracks the first and second wheel and propshaft orders, and the
    engine orders of the car's engine (E1 and E2 when it is not known), only
    while moving; measured RPM also places the engine orders at idle. A known
    engine's firing rhythm is analysed; without one a six's (E3) is not.
    """
    if words.electric:
        return [words.t("NEVER_MOTOR_ORDERS"), words.t("NEVER_WHEEL_BEARING")]
    items = [words.t("NEVER_ENGINE_MISFIRE")]
    if words.engine is None:
        items.append(words.t("NEVER_SIX_CYLINDER"))
    items.append(words.t("NEVER_WHEEL_BEARING"))
    if diagnosis["conditions"]["rpm_source"] != "measured":
        items.append(words.t("NEVER_IDLE_SHAKE"))
    return items


def unexplained_vibration(diagnosis: DiagnosisPayload) -> UnexplainedVibration | None:
    """The vibration a no-fault run felt that no checked cause explains: where, and how strong."""
    if diagnosis["verdict"] != "no_fault":
        return None
    return diagnosis["unexplained_vibration"]


def found_nothing(diagnosis: DiagnosisPayload) -> bool:
    """A no-fault run that felt no vibration either: its levels are the road's."""
    return diagnosis["verdict"] == "no_fault" and not diagnosis["unexplained_vibration"]
