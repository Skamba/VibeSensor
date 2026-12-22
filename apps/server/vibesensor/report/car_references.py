"""The car references a run was checked with, each with where it came from."""

from __future__ import annotations

from vibesensor.recording.run_schema import RunMetadata
from vibesensor.report.wording import Fact, Wording
from vibesensor.summary.diagnosis_contracts import ReferenceProvenanceValue, TestConditions

__all__ = ["car_references", "rpm_fact", "tire_size"]

_RPM_KEYS = {
    "measured": "RPM_MEASURED",
    "estimated_top_gear": "RPM_ESTIMATED_TOP_GEAR",
    "none": "RPM_NONE",
}


def car_references(
    words: Wording,
    conditions: TestConditions,
    *,
    size: str | None = None,
    name_axle: bool = False,
) -> list[Fact]:
    """Powertrain, layout, tire, final drive, top gear, and engine.

    The tire line leads with *size* when given; *name_axle* adds which axle the
    final drive belongs to.
    """
    facts = [Fact(words.t("COND_POWERTRAIN"), words.t(_powertrain_key(conditions)))]
    layout_key = _drive_layout_key(conditions)
    if layout_key is not None:
        facts.append(Fact(words.t("COND_DRIVE_LAYOUT"), words.t(layout_key)))

    tire = size
    circumference = conditions["tire_circumference_m"]
    if circumference is not None:
        around = words.t("COND_CIRCUMFERENCE", circumference=words.num(circumference, 3))
        tire = f"{size}, {around}" if size else around
    facts.append(
        Fact(words.t("COND_TIRE"), _with_provenance(words, tire, conditions["tire_provenance"]))
    )

    ratio = conditions["final_drive_ratio"]
    final_drive = _ratio_text(words, ratio, conditions["final_drive_provenance"])
    axle = conditions.get("final_drive_axle")
    if name_axle and axle is not None and ratio is not None:
        final_drive = f"{final_drive}, {words.t(f'FINAL_DRIVE_AXLE_{axle.upper()}')}"
    facts.append(
        Fact(words.t("COND_FINAL_DRIVE_EV" if words.electric else "COND_FINAL_DRIVE"), final_drive)
    )

    # An EV has one fixed reduction and no engine.
    if not words.electric:
        gear = _ratio_text(words, conditions["gear_ratio"], conditions["gear_ratio_provenance"])
        facts += [
            Fact(words.t("COND_TOP_GEAR"), gear),
            Fact(words.t("COND_ENGINE"), _engine_text(words)),
        ]
    return facts


def rpm_fact(words: Wording, conditions: TestConditions) -> list[Fact]:
    """Where the engine speed came from; nothing for an EV, which has no engine."""
    if words.electric:
        return []
    return [Fact(words.t("COND_RPM"), words.t(_RPM_KEYS[conditions["rpm_source"]]))]


def tire_size(metadata: RunMetadata) -> str | None:
    settings = metadata.analysis_settings
    if settings.tire_width_mm <= 0 or settings.tire_aspect_pct <= 0 or settings.rim_in <= 0:
        return None
    return f"{settings.tire_width_mm:g}/{settings.tire_aspect_pct:g}R{settings.rim_in:g}"


def _powertrain_key(conditions: TestConditions) -> str:
    """The car's powertrain with what it means for the checks (PHEV: was the engine on?)."""
    fuel_type = conditions["fuel_type"]
    if fuel_type == "PHEV":
        measured = conditions["rpm_source"] == "measured"
        return "POWERTRAIN_PHEV_MEASURED" if measured else "POWERTRAIN_PHEV_ESTIMATED"
    return {"EV": "POWERTRAIN_EV", "ICE": "POWERTRAIN_ICE"}.get(
        fuel_type or "", "POWERTRAIN_UNKNOWN"
    )


def _drive_layout_key(conditions: TestConditions) -> str | None:
    """The drive layout line; an EV without one has no propshaft to assume, so none."""
    layout = conditions.get("drive_layout")
    if conditions["fuel_type"] == "EV":
        return f"DRIVE_LAYOUT_EV_{layout}" if layout is not None else None
    if layout is None:
        return "DRIVE_LAYOUT_UNKNOWN"
    if layout == "AWD" and conditions.get("propshaft") is False:
        return "DRIVE_LAYOUT_AWD_NO_PROPSHAFT"
    return f"DRIVE_LAYOUT_{layout}"


def _ratio_text(words: Wording, ratio: float | None, provenance: ReferenceProvenanceValue) -> str:
    return _with_provenance(words, words.num(ratio, 2) if ratio is not None else None, provenance)


def _with_provenance(
    words: Wording, value: str | None, provenance: ReferenceProvenanceValue
) -> str:
    """A car reference with where it came from; a missing one says it was not provided."""
    if value is None or provenance == "missing":
        return words.t("PROVENANCE_MISSING")
    return words.t(
        "COND_WITH_PROVENANCE", value=value, provenance=words.t(f"PROVENANCE_{provenance.upper()}")
    )


def _engine_text(words: Wording) -> str:
    """The engine and the firing order the run tested, or that only E1/E2 were."""
    name, firing = words.engine_name(), words.firing_code()
    if name is None or firing is None:
        return words.t("COND_ENGINE_UNKNOWN")
    return words.t("COND_ENGINE_PROFILE", engine=f"{name[:1].upper()}{name[1:]}", firing=firing)
