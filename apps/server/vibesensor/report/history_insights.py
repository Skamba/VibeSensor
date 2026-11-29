"""Assemble History's insights payload from one stored analysis.

History shows what the PDF shows: the owner page and checks come from
``report.view_model``, and the run-suitability warnings are worded as on the
PDF's quality page. The HTTP edge (``web.history_services``) only validates the
result against its response model.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, cast

from vibesensor.common.json_types import JsonObject, JsonValue, is_json_array, is_json_object
from vibesensor.history.projection import project_history_insights
from vibesensor.recording.run_metadata import run_metadata_from_mapping
from vibesensor.report.car_diagram import APP_LABEL_FONT_MM, car_diagram_layout
from vibesensor.report.run_quality import (
    failing_suitability_warnings,
    localize_warning_list,
    warning_codes_stated_by_checks,
)
from vibesensor.report.view_model import build_history_checks, build_owner_page
from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.run_context_warning import (
    RunContextWarningsInput,
    add_current_context_warnings,
)

if TYPE_CHECKING:
    from vibesensor.settings.car_settings import CarSettingsService

__all__ = ["build_history_insights"]


def build_history_insights(
    analysis: JsonObject,
    *,
    lang: str | None,
    speed_unit: str,
    current_car_reader: CarSettingsService | None = None,
) -> JsonObject:
    """Return the insights payload for *analysis* in *lang* (else the run's language).

    *analysis* is the stored analysis as ``HistoryRunService.get_insights``
    returns it. With *current_car_reader*, a warning is added when the active
    car no longer matches the car the run was recorded with.
    """
    resolved_lang = str(lang or analysis.get("lang") or "en")
    summary = cast(AnalysisSummary, analysis)
    # The PDF's page 1, built from the stored analysis by the same code.
    owner = build_owner_page(summary, lang=resolved_lang, speed_unit=speed_unit)
    insights = project_history_insights(analysis)
    owner_payload = dataclasses.asdict(owner)
    # History draws the PDF's car diagram, laid out for the app's label size.
    owner_payload["diagram"] = dataclasses.asdict(
        car_diagram_layout(owner.diagram, label_font_mm=APP_LABEL_FONT_MM)
    )
    insights["owner"] = cast(JsonValue, owner_payload)
    insights["checks"] = cast(
        JsonValue,
        dataclasses.asdict(
            build_history_checks(summary, lang=resolved_lang, speed_unit=speed_unit)
        ),
    )
    raw_warnings = insights.get("warnings")
    warnings: RunContextWarningsInput = raw_warnings if is_json_array(raw_warnings) else None
    if current_car_reader is not None:
        raw_metadata = insights.get("metadata")
        warnings = add_current_context_warnings(
            warnings,
            metadata=(
                run_metadata_from_mapping(raw_metadata) if is_json_object(raw_metadata) else None
            ),
            current_active_car_snapshot=current_car_reader.active_car_snapshot(),
        )
    insights["warnings"] = cast(
        JsonValue,
        _with_suitability_warnings(
            localize_warning_list(warnings, lang=resolved_lang),
            insights.get("run_suitability"),
            lang=resolved_lang,
            electric=_is_electric_run(insights),
            speed_unit=speed_unit,
        ),
    )
    return insights


def _is_electric_run(insights: JsonObject) -> bool:
    """Whether the run's diagnosis was for a battery-electric car (as the PDF decides)."""
    diagnosis = insights.get("diagnosis")
    conditions = diagnosis.get("conditions") if is_json_object(diagnosis) else None
    return is_json_object(conditions) and conditions.get("fuel_type") == "EV"


def _with_suitability_warnings(
    warnings: list[JsonObject],
    run_suitability: JsonValue,
    *,
    lang: str,
    electric: bool,
    speed_unit: str,
) -> list[JsonObject]:
    """Lead with the failing run-suitability checks, worded as on the PDF quality page.

    A warning that a failing check already states in full is dropped, as on the PDF.
    """
    rows = run_suitability if is_json_array(run_suitability) else []
    checks = [check for check in rows if is_json_object(check)]
    stated = warning_codes_stated_by_checks(checks)
    return [
        *cast(
            list[JsonObject],
            failing_suitability_warnings(lang, checks, electric=electric, speed_unit=speed_unit),
        ),
        *(warning for warning in warnings if warning.get("code") not in stated),
    ]
