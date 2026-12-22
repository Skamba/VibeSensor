"""Report view model: every string and number the PDF draws, built from one stored run.

Pure translation of the persisted analysis (``AnalysisSummary``, whose
``diagnosis`` block carries the verdict) plus the run metadata into localized
text. It never re-derives the verdict, levels, order labels, amplitudes, or
zones; the renderer in ``report/pdf.py`` only lays this out. The two pages are
built in ``owner_page`` and ``mechanic_page``.
"""

from __future__ import annotations

from dataclasses import dataclass

from vibesensor._version import __version__
from vibesensor.common.time_utils import format_run_timestamp
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.report.car_references import tire_size
from vibesensor.report.i18n import resolve_i18n, tr
from vibesensor.report.mechanic_page import MechanicPage, mechanic_page, run_speeds
from vibesensor.report.owner_page import OwnerPage, owner_page
from vibesensor.report.run_quality import (
    suitability_check_detail,
    warning_codes_stated_by_checks,
)
from vibesensor.report.wording import Fact, Wording, wording_for
from vibesensor.summary.contracts import AnalysisSummary

__all__ = ["QualityCheck", "QualitySection", "ReportView", "build_report_view"]


@dataclass(frozen=True, slots=True)
class QualityCheck:
    label: str
    state: str
    passed: bool
    detail: str


@dataclass(frozen=True, slots=True)
class QualitySection:
    """Data quality and traceability; one footer line when every check passed."""

    title: str
    all_passed: bool
    footer_line: str
    header: tuple[str, str, str]
    checks: tuple[QualityCheck, ...]
    warnings: tuple[str, ...]
    traceability: tuple[Fact, ...]


@dataclass(frozen=True, slots=True)
class ReportView:
    lang: str
    title: str
    header: tuple[Fact, ...]
    owner: OwnerPage
    mechanic: MechanicPage
    quality: QualitySection

    def page_label(self, page: int, total: int) -> str:
        return tr(self.lang, "PAGE_OF", page=page, total=total)


def build_report_view(
    analysis: AnalysisSummary,
    metadata: RunMetadata,
    *,
    lang: str | None = None,
    time_zone: str | None = None,
    speed_unit: str = "kmh",
) -> ReportView:
    """Build the full report view for one stored run in ``lang`` (default: the run's).

    Times show in IANA ``time_zone`` (the user's) when given, else in the offset
    recorded with the run. Speeds show in the user's ``speed_unit`` (``kmh`` or
    ``mps``), as on the History page.
    """
    words = wording_for(analysis, lang or analysis.get("lang") or metadata.language, speed_unit)
    return ReportView(
        lang=words.lang,
        title=words.t("REPORT_TITLE"),
        header=_header(words, analysis, metadata, time_zone),
        owner=owner_page(words, analysis),
        mechanic=mechanic_page(words, analysis, metadata),
        quality=_quality(words, analysis, metadata),
    )


def _header(
    words: Wording,
    analysis: AnalysisSummary,
    metadata: RunMetadata,
    time_zone: str | None,
) -> tuple[Fact, ...]:
    unknown = words.t("VALUE_UNKNOWN")
    return (
        Fact(words.t("HEADER_CAR"), _car_name(words, metadata)),
        Fact(words.t("HEADER_TIRES"), tire_size(metadata) or unknown),
        Fact(
            words.t("HEADER_DATE"),
            words.t("HEADER_DATE_CLOCK_NOT_SET")
            if metadata.start_time_unverified
            else format_run_timestamp(
                analysis.get("start_time_utc") or metadata.start_time_utc,
                time_zone=time_zone,
                recorded_utc_offset_seconds=metadata.recorded_utc_offset_seconds,
            )
            or unknown,
        ),
        Fact(words.t("HEADER_SPEEDS"), run_speeds(words, analysis)),
        Fact(words.t("HEADER_DURATION"), _duration(analysis["duration_s"])),
        Fact(words.t("HEADER_SENSORS"), str(analysis["sensor_count_used"])),
    )


def _car_name(words: Wording, metadata: RunMetadata) -> str:
    name = (metadata.car_name or "").strip()
    car_type = (metadata.car_type or "").strip()
    if name and car_type:
        return f"{name} ({car_type})"
    return name or car_type or words.t("VALUE_UNKNOWN")


def _duration(seconds: float) -> str:
    total = max(0, round(seconds))
    return f"{total // 60}:{total % 60:02d}"


def _quality(words: Wording, analysis: AnalysisSummary, metadata: RunMetadata) -> QualitySection:
    checks = tuple(
        QualityCheck(
            label=words.t(check["check_key"]),
            state=words.t("QUALITY_PASS" if check["state"] == "pass" else "QUALITY_WARN"),
            passed=check["state"] == "pass",
            detail=suitability_check_detail(
                words.lang, check, electric=words.electric, speed_unit=words.speed_unit
            ),
        )
        for check in analysis["run_suitability"]
    )
    stated = warning_codes_stated_by_checks(analysis["run_suitability"])
    warnings = tuple(
        words.t_or(
            f"QUALITY_WARNING_{warning['code'].upper()}",
            resolve_i18n(words.lang, warning["title"], tr=words.t),
        )
        for warning in analysis["warnings"]
        if warning["code"] not in stated
    )
    rate = analysis["raw_sample_rate_hz"]
    traceability = (
        Fact(words.t("TRACE_RUN"), analysis["run_id"]),
        Fact(words.t("TRACE_SENSOR"), analysis.get("sensor_model") or metadata.sensor_model),
        Fact(
            words.t("TRACE_FIRMWARE"),
            analysis.get("firmware_version") or metadata.firmware_version or "-",
        ),
        Fact(words.t("TRACE_SAMPLE_RATE"), f"{words.num(rate)} Hz" if rate else "-"),
        Fact(words.t("TRACE_VERSION"), __version__),
    )
    all_passed = all(check.passed for check in checks) and not warnings
    footer = " · ".join(
        [words.t("QUALITY_ALL_PASSED")] + [f"{fact.label} {fact.value}" for fact in traceability]
    )
    return QualitySection(
        title=words.t("QUALITY_TITLE"),
        all_passed=all_passed,
        footer_line=footer,
        header=(
            words.t("QUALITY_HEADER_CHECK"),
            words.t("QUALITY_HEADER_RESULT"),
            words.t("QUALITY_HEADER_DETAIL"),
        ),
        checks=checks,
        warnings=warnings,
        traceability=traceability,
    )
