"""Page 1: the verdict in plain words and what to do about it."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

from vibesensor.domain.locations import location_code_for_label
from vibesensor.report.coverage import found_nothing, no_fault_coverage, unexplained_vibration
from vibesensor.report.felt import felt_sentence
from vibesensor.report.i18n import resolve_i18n
from vibesensor.report.source_checks import checked_anything
from vibesensor.report.wording import SHAFT_ORDER_CODES, Wording, wording_for
from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.diagnosis_contracts import (
    DiagnosisAlternative,
    DiagnosisPayload,
    LocationAmplitudeRow,
)
from vibesensor.summary.run_context_warning import WARNING_CODE_SENSOR_LOOSE_MOUNT

__all__ = [
    "CarDiagram",
    "DiagramMarker",
    "OwnerPage",
    "OwnerTone",
    "build_owner_page",
    "owner_page",
]

_WHEEL_CORNERS = frozenset(
    {"front_left_wheel", "front_right_wheel", "rear_left_wheel", "rear_right_wheel"}
)
_AXLES = frozenset({"front_axle", "rear_axle"})
_WHEEL_ZONES = _WHEEL_CORNERS | _AXLES | {"all_wheels"}
_WEAK_REASON_KEYS = {
    "spread_across_locations": "WEAK_SPREAD",
    "narrow_speed_range": "WEAK_NARROW_SPEED",
    "intermittent": "WEAK_INTERMITTENT",
    "faint": "WEAK_FAINT",
    "single_sensor": "WEAK_SINGLE_SENSOR",
    "single_wheel_sensor": "WEAK_SINGLE_WHEEL_SENSOR",
    "coast_test_contradicts": "WEAK_COAST_CONTRADICTS",
    "manual_speed": "WEAK_MANUAL_SPEED",
    "loose_mount": "WEAK_LOOSE_MOUNT",
}
# Reasons about the sensors themselves: a fault's description states them too.
_SENSOR_REASONS = ("single_sensor", "single_wheel_sensor", "loose_mount")
_SPEED_DEPENDENCE_KEYS = {
    "vehicle_speed": "SPEED_DEPENDENCE_VEHICLE",
    "engine_speed": "SPEED_DEPENDENCE_ENGINE",
}
_RECAPTURE_KEYS = ("RECAPTURE_ROAD", "RECAPTURE_SWEEP", "RECAPTURE_HOLD", "RECAPTURE_COAST")
# An EV cannot coast in neutral: its motor stays coupled to the wheels.
_RECAPTURE_KEYS_EV = ("RECAPTURE_ROAD", "RECAPTURE_SWEEP", "RECAPTURE_HOLD")
_RECAPTURE_KEYS_BRAKES = ("RECAPTURE_ROAD", "RECAPTURE_BRAKE")
# The catalog suffix of a driveline fault's cause and step, per the parts to check
# (``driveline_parts``); a rear-wheel-drive car, or one without a layout, keeps
# the propshaft wording. Alone, ``front_drive`` is a car without a propshaft: its
# gearbox output shaft, final-drive pinion and differential bearings turn at the
# order. Next to ``propshaft_rear`` it is an AWD car's front axle, driven like the
# rear one by a propshaft (longitudinal AWD such as xDrive or quattro) into its
# differential pinion.
_DRIVELINE_PARTS_SUFFIX = {
    ("front_drive",): "_FRONT",
    ("front_drive", "propshaft_rear"): "_FRONT_REAR",
    ("propshaft_rear", "front_drive"): "_REAR_FRONT",
}
_NOT_CHECKED_STEP_KEYS = {
    "manual_speed": "STEP_NOT_CHECKED_MANUAL_SPEED",
    "speed_missing": "STEP_NOT_CHECKED_SPEED_MISSING",
    "no_tire_reference": "STEP_NOT_CHECKED_TIRE",
}
# The other cause a hedged diagnosis names, per source family.
_ALTERNATIVE_KEYS = {"WHEEL": "ALT_WHEEL", "DRIVELINE": "ALT_DRIVELINE", "ENGINE": "ALT_ENGINE"}


@dataclass(frozen=True, slots=True)
class DiagramMarker:
    """One sensor on the car diagram; ``ratio`` 1.0 is the strongest location.

    A run that found no vibration has no level to show: ``value`` is empty and
    ``ratio`` ``None``, so the diagram shows where the sensors were.
    """

    code: str
    label: str
    value: str
    ratio: float | None
    strongest: bool


@dataclass(frozen=True, slots=True)
class CarDiagram:
    zone: str | None
    markers: tuple[DiagramMarker, ...]
    front_label: str


OwnerTone = Literal["good", "caution", "strong", "moderate", "muted"]


@dataclass(frozen=True, slots=True)
class OwnerPage:
    """Page 1: verdict, one confidence level, plain description, what to do.

    History opens a run's diagnosis with this same page (``owner`` in the
    insights response), so the app and the PDF say the same thing.
    """

    verdict: str
    # The run's result in a few words ("Front-left wheel", "No significant
    # vibration"); History titles the run with it. The PDF does not draw it.
    result: str
    # The verdict box's color: "good" only when the run checked something and
    # found nothing; a run that checked nothing, or felt a vibration nothing
    # checked explains, is never shown as all clear. "caution" (amber): no
    # fault, but a sensor may be loose, which can hide one.
    tone: OwnerTone
    headline: str
    level: str | None
    confidence_label: str
    level_word: str | None
    level_meaning: str | None
    description: str
    candidate: str | None
    reasons_title: str | None
    reasons: tuple[str, ...]
    covered_title: str | None
    covered: str | None
    not_covered_title: str | None
    not_covered: tuple[str, ...]
    # How much of what the occupants feel the cause explains, and whether a
    # workshop would act on that level ("What the driver feels" in docs/metrics.md).
    felt_title: str | None
    felt: str | None
    next_step_title: str
    confirm_title: str | None
    confirm: str | None
    next_step: str
    fallback_step: str | None
    recapture_title: str | None
    recapture: tuple[str, ...]
    verify_title: str | None
    verify: str | None
    diagram: CarDiagram


def build_owner_page(analysis: AnalysisSummary, *, lang: str, speed_unit: str = "kmh") -> OwnerPage:
    """Page 1 of the report alone: what History opens a run's diagnosis with."""
    return owner_page(wording_for(analysis, lang, speed_unit), analysis)


def owner_page(words: Wording, analysis: AnalysisSummary) -> OwnerPage:
    diagnosis = analysis["diagnosis"]
    verdict, level = diagnosis["verdict"], diagnosis["confidence_level"]
    felt = felt_sentence(words, diagnosis)
    page = OwnerPage(
        verdict=verdict,
        result=words.t("RESULT_NO_FAULT"),
        tone=_owner_tone(diagnosis),
        headline=words.t("VERDICT_NO_FAULT"),
        confidence_label=words.t("CONFIDENCE"),
        level=level,
        level_word=words.t(f"LEVEL_{level.upper()}") if level else None,
        level_meaning=words.t(f"LEVEL_{level.upper()}_MEANING") if level else None,
        description="",
        candidate=None,
        reasons_title=None,
        reasons=(),
        covered_title=None,
        covered=None,
        not_covered_title=None,
        not_covered=(),
        felt_title=words.t("FELT_TITLE") if felt else None,
        felt=felt,
        next_step_title=words.t("NEXT_STEP"),
        confirm_title=None,
        confirm=None,
        next_step=words.t("STEP_NO_FAULT"),
        fallback_step=None,
        recapture_title=None,
        recapture=(),
        verify_title=None,
        verify=None,
        diagram=_diagram(words, diagnosis),
    )
    if verdict == "no_fault":
        return _no_fault_page(words, analysis, page)
    if verdict == "weak_evidence":
        return _weak_evidence_page(words, diagnosis, page)
    return _fault_page(words, diagnosis, page)


def _no_fault_page(words: Wording, analysis: AnalysisSummary, page: OwnerPage) -> OwnerPage:
    diagnosis = analysis["diagnosis"]
    description, covered, not_covered = no_fault_coverage(words, analysis)
    page = replace(
        page,
        description=description,
        covered_title=words.t("COVERED"),
        covered=covered,
        not_covered_title=words.t("NOT_COVERED"),
        not_covered=not_covered,
    )
    loose = _loose_sensors(words, analysis)
    if loose is not None:
        page = replace(page, description=f"{description} {loose}", tone="caution")
    if not checked_anything(diagnosis):
        # Nothing was compared with any rhythm: no result, and what fixes that.
        step = _NOT_CHECKED_STEP_KEYS.get(_not_checked_reason(diagnosis), "STEP_NOT_CHECKED")
        return replace(
            page,
            headline=words.t("VERDICT_NOT_CHECKED"),
            result=words.t("RESULT_NOT_CHECKED"),
            next_step=words.t(step),
        )
    unexplained = unexplained_vibration(diagnosis)
    if unexplained is not None:
        # A vibration was there; it just followed nothing the run could check.
        return replace(
            page,
            headline=words.t("VERDICT_UNEXPLAINED"),
            result=words.t("RESULT_UNEXPLAINED"),
            next_step=words.t("STEP_UNEXPLAINED", location=words.location(unexplained["location"])),
        )
    return page


def _weak_evidence_page(words: Wording, diagnosis: DiagnosisPayload, page: OwnerPage) -> OwnerPage:
    reasons = tuple(_weak_reason(words, reason) for reason in diagnosis["weak_reasons"])
    recapture = tuple(
        words.t(key, **words.test_speeds()) for key in _recapture_keys(words, diagnosis)
    )
    if _unlocated_wheel(diagnosis):
        recapture = (words.t("STEP_WHEEL_UNLOCATED"), *recapture)
    return replace(
        page,
        headline=words.t("VERDICT_WEAK"),
        result=words.t("RESULT_WEAK"),
        description=_description(words, diagnosis),
        candidate=words.t("VERDICT_WEAK_CANDIDATE", cause=_cause(words, diagnosis)),
        reasons_title=words.t("WEAK_REASONS_TITLE") if reasons else None,
        reasons=reasons,
        next_step=words.t("RECAPTURE_TITLE"),
        recapture_title=words.t("RECAPTURE_TITLE"),
        recapture=recapture,
    )


def _fault_page(words: Wording, diagnosis: DiagnosisPayload, page: OwnerPage) -> OwnerPage:
    sensor_reasons = [
        _weak_reason(words, reason)
        for reason in _SENSOR_REASONS
        if reason in diagnosis["weak_reasons"]
    ]
    page = replace(
        page,
        headline=words.t("VERDICT_LIKELY_CAUSE", cause=_cause(words, diagnosis)),
        result=_fault_result(words, diagnosis),
        description=" ".join(filter(None, [_description(words, diagnosis), *sensor_reasons])),
        verify_title=words.t("VERIFY_TITLE"),
        verify=_verify(words, diagnosis),
    )
    if diagnosis["confidence_level"] == "moderate":
        confirm = _confirm_check(words, diagnosis)
        if confirm is None:
            page = replace(page, level_meaning=words.t("LEVEL_MODERATE_COAST_DONE_MEANING"))
        else:
            page = replace(page, confirm_title=words.t("CONFIRM_FIRST"), confirm=confirm)
    if _unlocated_wheel(diagnosis):
        # Locating the wheel comes first; the shop route is the alternative.
        return replace(
            page,
            next_step=words.t("STEP_WHEEL_UNLOCATED"),
            fallback_step=words.t("STEP_WHEEL_UNLOCATED_ALTERNATIVE"),
        )
    zone, step_key = words.zone(diagnosis), _step_key(words, diagnosis)
    next_step = words.t(step_key, zone=zone)
    if _propshaft_assumed(words, diagnosis):
        next_step = f"{next_step} {words.t('STEP_LAYOUT_UNKNOWN')}"
    fallback = _alternative_step(words, diagnosis)
    if fallback is None:
        fallback = words.t("FALLBACK_PREFIX", step=words.t(f"{step_key}_FALLBACK", zone=zone))
    return replace(page, next_step=next_step, fallback_step=fallback)


def _owner_tone(diagnosis: DiagnosisPayload) -> OwnerTone:
    """The verdict's color: green only for a clean run that checked something.

    A no-fault run with a loose sensor is amber instead (``_owner_page``).
    """
    if diagnosis["verdict"] == "no_fault":
        clear = checked_anything(diagnosis) and unexplained_vibration(diagnosis) is None
        return "good" if clear else "muted"
    if diagnosis["verdict"] == "weak_evidence":
        return "muted"
    level = diagnosis["confidence_level"]
    if level == "strong" or level == "moderate":
        return level
    return "muted"


def _loose_sensors(words: Wording, analysis: AnalysisSummary) -> str | None:
    """Which sensors may be loose, from the ``sensor_loose_mount`` warnings.

    A no-fault run states it on page 1: a loose sensor can hide a fault.
    """
    locations = [
        resolve_i18n(words.lang, title.get("location"), tr=words.t)
        for warning in analysis["warnings"]
        if warning["code"] == WARNING_CODE_SENSOR_LOOSE_MOUNT
        and isinstance(title := warning["title"], dict)
    ]
    if not locations:
        return None
    key = "VERDICT_NO_FAULT_LOOSE_MOUNT" if len(locations) == 1 else "VERDICT_NO_FAULT_LOOSE_MOUNTS"
    return words.t(key, locations=words.join(locations))


def _not_checked_reason(diagnosis: DiagnosisPayload) -> str:
    """Why the wheels (the first check) could not be checked; that fixes the rest too."""
    return next(
        (
            check["reason"]
            for check in diagnosis["source_checks"]
            if check["status"] == "not_testable" and check["reason"]
        ),
        "",
    )


def _recapture_keys(words: Wording, diagnosis: DiagnosisPayload) -> tuple[str, ...]:
    if diagnosis["source"] == "brakes":
        # Brake judder needs braking from speed, not a sweep or a coast-down.
        return _RECAPTURE_KEYS_BRAKES
    return _RECAPTURE_KEYS_EV if words.electric else _RECAPTURE_KEYS


def _weak_reason(words: Wording, reason: str) -> str:
    key = _WEAK_REASON_KEYS.get(reason)
    return words.t(words.driveline_key(key)) if key is not None else reason


def _unlocated_wheel(diagnosis: DiagnosisPayload) -> bool:
    """A wheel/tire fault felt strongest away from the wheels (no wheel sensor near it)."""
    return diagnosis["source"] == "wheel/tire" and diagnosis["zone"] not in _WHEEL_ZONES


def _corner(label: str | None) -> bool:
    return label is not None and location_code_for_label(label) in _WHEEL_CORNERS


def _cause(words: Wording, diagnosis: DiagnosisPayload) -> str:
    if _unlocated_wheel(diagnosis):
        if diagnosis["zone"] is None and _corner(diagnosis["location"]):
            # The only wheel with a sensor feels every wheel's imbalance.
            return words.t("CAUSE_WHEEL_ONE_SENSOR", location=words.location(diagnosis["location"]))
        return words.t("CAUSE_WHEEL_UNLOCATED", zone=words.zone(diagnosis))
    if diagnosis["source"] == "brakes":
        # The axle whose discs judder; without one, where it was felt.
        zone = diagnosis["zone"]
        if zone in _AXLES:
            return words.t("CAUSE_BRAKES", zone=words.t(f"ZONE_{zone.upper()}"))
        return words.t("CAUSE_BRAKES_UNLOCATED", zone=words.location(diagnosis["location"]))
    key = words.source_key(diagnosis["source"]) or "OTHER"
    if key == "DRIVELINE":
        key += _driveline_suffix(diagnosis)
    cause = words.t(f"CAUSE_{key}", zone=words.zone(diagnosis))
    alternative = diagnosis.get("alternative")
    if alternative is None:
        return cause
    return words.t("CAUSE_OR", cause=cause, other=_alternative_text(words, alternative))


def _fault_result(words: Wording, diagnosis: DiagnosisPayload) -> str:
    """The cause in a few words: the wheel, axle, or part to look at."""
    source, zone = diagnosis["source"], diagnosis["zone"] or ""
    key = words.source_key(source)
    if source == "wheel/tire" and zone in _WHEEL_CORNERS:
        text = words.t(f"LOC_{zone.upper()}")
    elif source in {"wheel/tire", "brakes"} and zone in _AXLES:
        text = words.t(f"RESULT_{key}_{zone.upper()}")
    elif key is not None:
        text = words.t(f"SOURCE_{key}")
    else:
        # An order no source family owns: where it was strongest.
        text = words.location(diagnosis["location"])
    alternative = diagnosis.get("alternative")
    if alternative is not None and (other := words.source_key(alternative["source"])) is not None:
        text = words.t("RESULT_OR", result=text, other=words.t(f"SOURCE_{other}_NOUN"))
    return f"{text[:1].upper()}{text[1:]}"


def _alternative_text(words: Wording, alternative: DiagnosisAlternative) -> str:
    """The other cause of a hedged diagnosis, with its order code."""
    code = alternative["order_code"]
    key = words.source_key(alternative["source"]) or "OTHER"
    if key == "ENGINE" and (role := words.engine_role(code)) is not None:
        return words.t(f"ALT_ENGINE_{role.upper()}", engine=words.engine_name(), code=code)
    return words.t(words.driveline_key(_ALTERNATIVE_KEYS.get(key, "ALT_ENGINE")), code=code)


def _driveline_suffix(diagnosis: DiagnosisPayload) -> str:
    """Catalog suffix for the driveline parts to check (none: the propshaft wording)."""
    return _DRIVELINE_PARTS_SUFFIX.get(tuple(diagnosis.get("driveline_parts", ())), "")


def _propshaft_assumed(words: Wording, diagnosis: DiagnosisPayload) -> bool:
    """A driveline-order fault on an engined car whose drive layout was not given."""
    return (
        words.layout_unknown
        and diagnosis["source"] == "driveline"
        and diagnosis["order_code"] in SHAFT_ORDER_CODES
    )


def _step_key(words: Wording, diagnosis: DiagnosisPayload) -> str:
    code = diagnosis["order_code"]
    if diagnosis["source"] == "brakes":
        # Judder at the wheel order while braking: the discs, not the wheels.
        return "STEP_BRAKES"
    if not code:
        return "STEP_OTHER"
    if code in SHAFT_ORDER_CODES:
        if words.electric:
            return f"STEP_{code}_EV"
        if diagnosis["source"] == "driveline":
            return f"STEP_{code}{_driveline_suffix(diagnosis)}"
    if diagnosis["source"] == "engine" and (role := words.engine_role(code)) is not None:
        return f"STEP_ENGINE_{role.upper()}"
    return f"STEP_{code}"


def _alternative_step(words: Wording, diagnosis: DiagnosisPayload) -> str | None:
    """A hedged diagnosis's step for the other cause, should the coast-down point to it."""
    alternative = diagnosis.get("alternative")
    if alternative is None:
        return None
    other: DiagnosisPayload = {
        **diagnosis,
        "source": alternative["source"],
        "order_code": alternative["order_code"],
        "driveline_parts": [],
    }
    return words.t(
        "STEP_HEDGE_OTHER", step=words.t(_step_key(words, other), zone=words.zone(other))
    )


def _confirm_check(words: Wording, diagnosis: DiagnosisPayload) -> str | None:
    """The cheap check for a Moderate fault; ``None`` when the guided coast-down already did it."""
    if diagnosis["source"] == "brakes":
        return words.t("CONFIRM_BRAKES", **words.test_speeds())
    if diagnosis["source"] == "wheel/tire":
        if diagnosis["zone"] in _WHEEL_CORNERS:
            return words.t("CONFIRM_WHEEL", zone=words.zone(diagnosis))
        if diagnosis["zone"] in _AXLES:
            return words.t("CONFIRM_AXLE")
        # On all four wheels a swap moves nothing, and with no axle named a swap
        # shows nothing; the coast-down still tells it from the engine.
    if words.electric:
        # No neutral decouples an EV's motor: a repeat of the same drive is the check.
        return words.t("CONFIRM_REPEAT_EV")
    if diagnosis["speed_dependence"] is not None:
        return None
    return words.t("CONFIRM_NEUTRAL")


def _strongest_two(diagnosis: DiagnosisPayload) -> list[LocationAmplitudeRow]:
    return [row for row in diagnosis["location_amplitudes"] if row["amplitude_mg"] is not None][:2]


def _description(words: Wording, diagnosis: DiagnosisPayload) -> str:
    """What repeats, at which frequency, where, and over which speeds; then what it follows."""
    parts = [
        _rhythm_phrase(words, diagnosis),
        _location_phrase(words, diagnosis),
        _speeds_phrase(words, diagnosis),
    ]
    if diagnosis["dominant_phase"] == "braking" and diagnosis["source"] == "brakes":
        parts.append(words.t("DESC_ONLY_WHILE_BRAKING"))
    sentence = ", ".join(part for part in parts if part)
    sentences = [f"{sentence[:1].upper()}{sentence[1:]}."] if sentence else []
    dependence = diagnosis["speed_dependence"]
    if dependence is not None:
        sentences.append(words.t(_SPEED_DEPENDENCE_KEYS[dependence]))
    alternative = diagnosis.get("alternative")
    if alternative is not None:
        sentences.append(words.t("DESC_HEDGE", other=_alternative_text(words, alternative)))
    elif any(check["reason"] == "same_rhythm_as_candidate" for check in diagnosis["source_checks"]):
        sentences.append(words.t("DESC_ENGINE_SAME_RHYTHM"))
    return " ".join(sentences)


def _rhythm_phrase(words: Wording, diagnosis: DiagnosisPayload) -> str | None:
    code, hz = diagnosis["order_code"], diagnosis["frequency_hz"]
    speed = diagnosis["reference_speed_kmh"]
    if hz is None:
        return None
    if not code or speed is None:
        return words.t("DESC_FREQUENCY", hz=words.hz(hz))
    order = words.order_text(code)
    role = words.engine_role(code) if diagnosis["source"] == "engine" else None
    if role is not None:
        order = f"{order} ({words.t(f'ORDER_NOTE_{role.upper()}', engine=words.engine_name())})"
    elif code == "E2" and words.engine is None:
        order = f"{order} ({words.t('ORDER_E2_NOTE')})"
    return words.t("DESC_ORDER", order=order, hz=words.hz(hz), speed=words.speed(speed))


def _location_phrase(words: Wording, diagnosis: DiagnosisPayload) -> str | None:
    top = _strongest_two(diagnosis)
    if not top:
        return None
    location = words.location(top[0]["location"])
    if len(diagnosis["location_amplitudes"]) == 1:
        # Nothing to compare with: the one sensor is not where it is strongest.
        return words.t("DESC_ONLY_SENSOR", location=location)
    second_ratio = top[1]["ratio_to_strongest"] if len(top) == 2 else None
    if second_ratio is None:
        return words.t("DESC_STRONGEST_AT", location=location)
    if second_ratio == 0:
        # The order's own level is over the floor at no other sensor: no ratio to give.
        return words.t("DESC_ONLY_MEASURED_AT", location=location)
    if not diagnosis["location_dominant"]:
        # The diagnosis's location leads a near tie, so it may be a little weaker.
        return words.t("DESC_SIMILAR", location=location, other=words.location(top[1]["location"]))
    ratio = (top[0]["amplitude_mg"] or 0.0) / (top[1]["amplitude_mg"] or 1.0)
    return words.t("DESC_STRONGER", ratio=words.ratio(ratio), location=location)


def _speeds_phrase(words: Wording, diagnosis: DiagnosisPayload) -> str | None:
    low, high = diagnosis["speed_min_kmh"], diagnosis["speed_max_kmh"]
    if low is None or high is None:
        return None
    if diagnosis["speed_span"] == "range":
        return words.t("DESC_PRESENT_RANGE", low=words.speed_number(low), high=words.speed(high))
    return words.t("DESC_PRESENT_AT", speeds=words.speed_range(low, high))


def _verify(words: Wording, diagnosis: DiagnosisPayload) -> str:
    text = words.t("VERIFY_BODY")
    top = _strongest_two(diagnosis)
    if diagnosis["amplitude_basis"] == "order" and top and top[0]["amplitude_mg"] is not None:
        level = words.t(
            "VERIFY_LEVEL",
            location=words.location(top[0]["location"]),
            amplitude=f"{diagnosis['order_code'] or ''} {words.mg(top[0]['amplitude_mg'])}".strip(),
        )
        text = f"{text} {level}"
    return text


def _diagram(words: Wording, diagnosis: DiagnosisPayload) -> CarDiagram:
    """The sensors on the car, each with the level of the vibration the run found.

    A run that found none shows only where its sensors were: each location's
    strongest peak is then the road's broadband shake (at a wheel, mostly its
    wheel hop, about 2 g at motorway speed on any car), which a level beside a
    "No significant vibration" verdict would read as a fault.
    """
    nothing = found_nothing(diagnosis)
    markers: list[DiagramMarker] = []
    for index, row in enumerate(diagnosis["location_amplitudes"]):
        code = location_code_for_label(row["location"])
        if code is None:
            continue
        # 0 mg: the order did not reach this sensor, so it was not detected there.
        amplitude = None if nothing else row["amplitude_mg"] or None
        not_detected = "" if nothing else "-"
        markers.append(
            DiagramMarker(
                code=code,
                label=words.location(row["location"]),
                value=words.mg(amplitude) if amplitude is not None else not_detected,
                ratio=None if nothing else row["ratio_to_strongest"],
                strongest=index == 0 and amplitude is not None,
            )
        )
    return CarDiagram(
        zone=diagnosis["zone"] if diagnosis["verdict"] != "no_fault" else None,
        markers=tuple(markers),
        front_label=words.t("DIAGRAM_FRONT"),
    )
