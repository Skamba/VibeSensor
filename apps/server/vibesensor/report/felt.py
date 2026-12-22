"""What the occupants feel: each cause's level at their sensor against a workshop's limit."""

from __future__ import annotations

from dataclasses import dataclass

from vibesensor.domain.locations import location_code_for_label
from vibesensor.report.wording import Wording
from vibesensor.summary.diagnosis_contracts import DiagnosisPayload, FeltCauseRow, FeltPayload

__all__ = ["FeltRow", "felt_sentence", "felt_table"]

_FELT_SEATS = frozenset(
    {"driver_seat", "front_passenger_seat", "rear_left_seat", "rear_center_seat", "rear_right_seat"}
)
# The share in words follows the number: "about half" around 50 %, "most" only
# clearly above half.
_FELT_SHARE_KEYS = (
    (0.9, "FELT_SHARE_ALL"),
    (0.6, "FELT_SHARE_MOST"),
    (0.4, "FELT_SHARE_HALF"),
    (0.0, "FELT_SHARE_PART"),
)
_FELT_WORKSHOP_KEYS = {"WHEEL": "FELT_WORKSHOP_WHEEL", "ENGINE": "FELT_WORKSHOP_ENGINE"}
type _FeltTable = tuple[str | None, tuple[str, ...], tuple[FeltRow, ...], str | None]


@dataclass(frozen=True, slots=True)
class FeltRow:
    """One cause's level at the felt reference sensor against the workshop level."""

    cause: str
    level: str
    share: str
    judged: str
    workshop: str
    first: bool


def felt_sentence(words: Wording, diagnosis: DiagnosisPayload) -> str | None:
    """How much of what the occupants feel the diagnosed cause explains, and how
    a workshop would judge its level there."""
    felt = _felt(diagnosis)
    if felt is None:
        return None
    reference = felt["reference"]
    if reference is None:
        fallback = felt["fallback"]
        return words.t(f"FELT_FALLBACK_{fallback.upper()}") if fallback else None
    where = words.location(reference)
    row = _felt_measured(
        next((row for row in felt["causes"] if row["source"] == diagnosis["source"]), None)
    )
    if row is None:
        return words.t("FELT_NOT_MEASURED", location=where)
    share = row["share"] or 0.0
    share_key = next(key for floor, key in _FELT_SHARE_KEYS if share >= floor)
    low, high = row["speed_min_kmh"], row["speed_max_kmh"]
    parts = [
        words.t(
            "FELT_SHARE",
            location=where,
            share=words.t(share_key),
            speeds=words.speed_range(low, high),
        )
        if low is not None and high is not None
        else words.t("FELT_SHARE_ANY_SPEED", location=where, share=words.t(share_key))
    ]
    severity = _felt_severity(words, row, diagnosis["source"])
    if severity is not None:
        parts.append(severity)
        if location_code_for_label(reference) not in _FELT_SEATS:
            parts.append(words.t("FELT_NOT_SEAT", location=where))
    return " ".join(parts)


def _felt_severity(words: Wording, row: FeltCauseRow, source: str | None) -> str | None:
    severity, limit, normal = row["severity"], row["workshop_mg"], row["normal_mg"]
    if severity is None or limit is None:
        return None
    key = words.source_key(source) or ""
    if severity == "workshop":
        return words.t(_FELT_WORKSHOP_KEYS.get(key, "FELT_WORKSHOP"), limit=words.mg(limit))
    if severity == "normal" and normal is not None:
        return words.t("FELT_NORMAL", normal=words.mg(normal))
    below = words.t("FELT_BELOW_WORKSHOP", limit=words.mg(limit))
    return f"{below} {words.t('FELT_BELOW_WORKSHOP_WHEEL')}" if key == "WHEEL" else below


def felt_table(words: Wording, diagnosis: DiagnosisPayload) -> _FeltTable:
    """Page 2's felt table (title, header, rows, note): every cause at the felt
    reference against its workshop level; no title when there is nothing to show."""
    felt = _felt(diagnosis)
    if felt is None:
        return None, (), (), None
    reference = felt["reference"]
    if reference is None:
        note = felt_sentence(words, diagnosis)
        return (words.t("FELT_TABLE_TITLE") if note else None), (), (), note
    where = words.location(reference)
    note = words.t("FELT_TABLE_BASIS")
    if location_code_for_label(reference) not in _FELT_SEATS:
        note = f"{note} {words.t('FELT_NOT_SEAT', location=where)}"
    header = tuple(
        words.t(key, location=where)
        for key in (
            "FELT_COL_CAUSE",
            "FELT_COL_LEVEL",
            "FELT_COL_SHARE",
            "FELT_COL_JUDGED",
            "FELT_COL_WORKSHOP",
        )
    )
    rows = tuple(
        _felt_row(words, row, first=index == 0) for index, row in enumerate(felt["causes"])
    )
    return words.t("FELT_TABLE_TITLE_AT", location=where), header, rows, note


def _felt_row(words: Wording, row: FeltCauseRow, *, first: bool) -> FeltRow:
    key = words.source_key(row["source"])
    source = words.t(f"SOURCE_{key}") if key else row["source"]
    measured = _felt_measured(row) is not None
    limit, normal = row["workshop_mg"], row["normal_mg"]
    workshop = words.mg(limit) if limit is not None else "-"
    if normal is not None:
        workshop = words.t("FELT_WORKSHOP_WITH_NORMAL", limit=workshop, normal=words.mg(normal))
    severity = row["severity"]
    return FeltRow(
        cause=f"{source} ({', '.join(row['order_codes'])})",
        level=words.mg(row["level_mg"]) if measured else words.t("FELT_NOT_MEASURABLE"),
        share=words.share(row["share"]) if row["share"] is not None and measured else "-",
        judged=words.t(f"FELT_JUDGED_{severity.upper()}") if severity else "-",
        workshop=workshop,
        first=first and measured,
    )


def _felt(diagnosis: DiagnosisPayload) -> FeltPayload | None:
    """The run's felt ranking; ``None`` on a no-fault run or one analysed before it existed."""
    if diagnosis["verdict"] == "no_fault":
        return None
    return diagnosis.get("felt")


def _felt_measured(row: FeltCauseRow | None) -> FeltCauseRow | None:
    return row if row is not None and row["level_mg"] > 0 else None
