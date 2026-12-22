"""What each source check of a run found, or why it could not be made, in words."""

from __future__ import annotations

from dataclasses import dataclass

from vibesensor.report.car_references import car_references, rpm_fact
from vibesensor.report.wording import Fact, Wording, wording_for
from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.diagnosis_contracts import DiagnosisPayload

__all__ = [
    "HistoryChecks",
    "build_history_checks",
    "check_text",
    "checked_anything",
    "ruled_out_lines",
]

_CHECKED_STATUSES = frozenset({"candidate", "ruled_out", "ruled_out_estimated"})
# Why a check could not be made, or which estimate it rests on, as the catalog
# names it. A text's key is what the reader needs to know followed by this:
# COULDNT_TEST_TIRE says how to close the gap, NOT_TESTABLE_TIRE names it for a
# workshop, CHECKED_HEDGE_FINAL_DRIVE is a few words, CHECKED_LIMITED_FINAL_DRIVE
# what the estimate leaves open, RULED_OUT_ESTIMATED_FINAL_DRIVE the workshop's.
_REASON_KEYS = {
    "no_tire_reference": "TIRE",
    "no_drive_reference": "DRIVE",
    "no_engine_reference": "ENGINE",
    "manual_speed": "MANUAL_SPEED",
    "speed_missing": "SPEED_MISSING",
    "engine_not_running": "ENGINE_NOT_RUNNING",
    "same_rhythm_as_candidate": "SAME_RHYTHM",
    "no_braking": "NO_BRAKING",
    "estimated_final_drive": "FINAL_DRIVE",
    "estimated_top_gear": "TOP_GEAR",
    "top_gear_assumed": "ENGINE_TOP_GEAR",
    "engine_may_be_off": "ENGINE_MAY_BE_OFF",
    "regen_braking": "REGEN_BRAKING",
}
# The engine's own wording: measured RPM tests it without the tire size or ratios, and
# an estimated RPM always assumes top gear.
_ENGINE_CHECK_KEYS = {
    "COULDNT_TEST_TIRE": "COULDNT_TEST_ENGINE_TIRE",
    "COULDNT_TEST_DRIVE": "COULDNT_TEST_ENGINE_DRIVE",
    "CHECKED_HEDGE_FINAL_DRIVE": "CHECKED_HEDGE_ENGINE_FINAL_DRIVE",
    "CHECKED_LIMITED_FINAL_DRIVE": "CHECKED_LIMITED_ENGINE_FINAL_DRIVE",
}
# An EV's motor turns at wheel speed x its reduction ratio, which the car keeps as
# its final drive: the motor's wording names the reduction ratio.
_MOTOR_CHECK_KEYS = {
    "NOT_TESTABLE_DRIVE": "NOT_TESTABLE_MOTOR_DRIVE",
    "RULED_OUT_ESTIMATED_FINAL_DRIVE": "RULED_OUT_ESTIMATED_MOTOR_FINAL_DRIVE",
    "COULDNT_TEST_DRIVE": "COULDNT_TEST_MOTOR_DRIVE",
    "CHECKED_HEDGE_FINAL_DRIVE": "CHECKED_HEDGE_MOTOR_FINAL_DRIVE",
    "CHECKED_LIMITED_FINAL_DRIVE": "CHECKED_LIMITED_MOTOR_FINAL_DRIVE",
}
# A wheel or propshaft order not told apart from the diagnosed engine order: the
# engine order turns at its rhythm in top gear.
_ROAD_CHECK_KEYS = {
    "NOT_TESTABLE_SAME_RHYTHM": "NOT_TESTABLE_SAME_RHYTHM_ROAD",
    "COULDNT_TEST_SAME_RHYTHM": "COULDNT_TEST_SAME_RHYTHM_ROAD",
}
_SOURCE_CHECK_KEYS = {
    "ENGINE": _ENGINE_CHECK_KEYS,
    "MOTOR": _MOTOR_CHECK_KEYS,
    "WHEEL": _ROAD_CHECK_KEYS,
    "DRIVELINE": _ROAD_CHECK_KEYS,
}

# Reasons a source was ruled out that have their own sentence.
_OWN_RULED_OUT_TEXT = frozenset(
    {"stayed_in_neutral", "stopped_in_neutral", "only_while_braking", "faint_only"}
)


@dataclass(frozen=True, slots=True)
class HistoryChecks:
    """History's lists of the sources the run checked, could not check, or that the
    car does not have, each with why, and the car references the checks used."""

    checked_title: str
    checked: tuple[Fact, ...]
    not_checked_title: str
    not_checked: tuple[Fact, ...]
    not_applicable_title: str
    not_applicable: tuple[Fact, ...]
    references_title: str
    references: tuple[Fact, ...]


def build_history_checks(
    analysis: AnalysisSummary, *, lang: str, speed_unit: str = "kmh"
) -> HistoryChecks:
    """What History lists under a diagnosis: each source check and the car references.

    Worded with the PDF's own texts for the same checks.
    """
    words = wording_for(analysis, lang, speed_unit)
    diagnosis = analysis["diagnosis"]
    checked: list[Fact] = []
    not_checked: list[Fact] = []
    not_applicable: list[Fact] = []
    for check in diagnosis["source_checks"]:
        key = words.source_key(check["source"])
        if key is None:
            continue
        # The engine an EV lacks is named the combustion engine.
        label = words.t(
            "SOURCE_COMBUSTION_ENGINE" if words.electric and key == "ENGINE" else f"SOURCE_{key}"
        )
        status, reason = check["status"], check["reason"]
        if status == "not_applicable":
            not_applicable.append(Fact(label, words.t("CHECK_NOT_APPLICABLE_ELECTRIC")))
        elif status == "not_testable" and reason:
            not_checked.append(Fact(label, check_text(words, "COULDNT_TEST", key, reason)))
        elif status == "candidate":
            checked.append(Fact(label, words.t("CHECK_CANDIDATE")))
        elif status == "ruled_out_estimated" and reason:
            checked.append(Fact(label, check_text(words, "CHECKED_LIMITED", key, reason)))
        else:
            checked.append(Fact(label, _ruled_out_text(words, key, reason)))
    conditions = diagnosis["conditions"]
    return HistoryChecks(
        checked_title=words.t("CHECKS_CHECKED_TITLE"),
        checked=tuple(checked),
        not_checked_title=words.t("CHECKS_NOT_CHECKED_TITLE"),
        not_checked=tuple(not_checked),
        not_applicable_title=words.t("CHECKS_NOT_APPLICABLE_TITLE"),
        not_applicable=tuple(not_applicable),
        references_title=words.t("CHECKS_REFERENCES_TITLE"),
        references=(*car_references(words, conditions), *rpm_fact(words, conditions)),
    )


def ruled_out_lines(words: Wording, diagnosis: DiagnosisPayload) -> tuple[str, ...]:
    """The workshop page's line per source other than the diagnosed one."""
    lines: list[str] = []
    for check in diagnosis["source_checks"]:
        key = words.source_key(check["source"])
        status, reason = check["status"], check["reason"] or ""
        if key is None or status == "candidate":
            continue
        source = words.t(f"SOURCE_{key}")
        if status == "not_applicable":
            source, detail = words.t("SOURCE_COMBUSTION_ENGINE"), words.t("NOT_APPLICABLE_ELECTRIC")
        elif status == "not_testable":
            detail = check_text(words, "NOT_TESTABLE", key, reason)
        elif status == "ruled_out_estimated":
            detail = check_text(words, "RULED_OUT_ESTIMATED", key, reason)
        else:
            detail = _ruled_out_text(words, key, reason)
        lines.append(f"{source}: {detail}")
    return tuple(lines)


def _ruled_out_text(words: Wording, source_key: str, reason: str | None) -> str:
    if reason and reason in _OWN_RULED_OUT_TEXT:
        return words.t(f"RULED_OUT_{reason.upper()}")
    return words.t(words.driveline_key(f"RULED_OUT_{source_key}"))


def check_text(words: Wording, prefix: str, source_key: str, reason: str) -> str:
    """The catalog's *prefix* text for *reason*, in the source's own wording if it has one."""
    key = f"{prefix}_{_REASON_KEYS[reason]}"
    key = _SOURCE_CHECK_KEYS.get(source_key, {}).get(key, key)
    # The brakes' texts name the speed to brake from.
    return words.t(key, **words.test_speeds())


def checked_anything(diagnosis: DiagnosisPayload) -> bool:
    """Whether the run compared any source's rhythm with what it measured."""
    return any(check["status"] in _CHECKED_STATUSES for check in diagnosis["source_checks"])
