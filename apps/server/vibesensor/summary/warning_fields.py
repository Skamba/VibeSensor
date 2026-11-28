"""Boundary serialization helpers for run-context summary warnings."""

from __future__ import annotations

from vibesensor.common.json_utils import payload_value_from_json
from vibesensor.summary.contracts import SummaryWarningResponse
from vibesensor.summary.run_context_warning import (
    RunContextWarning,
    RunContextWarningsInput,
    normalize_run_context_warnings,
)


def summary_warning_payload(warning: RunContextWarning) -> SummaryWarningResponse:
    """Serialize a run-context warning into the persisted/API summary payload shape."""
    payload: SummaryWarningResponse = {
        "code": warning.code,
        "severity": warning.severity,
        "applies_to": warning.applies_to,
        "title": payload_value_from_json(warning.title),
        "detail": payload_value_from_json(warning.detail),
    }
    return payload


def summary_warning_payloads(
    warnings: RunContextWarningsInput,
) -> list[SummaryWarningResponse]:
    """Serialize warning models into the summary payload list shape."""
    return [
        summary_warning_payload(warning) for warning in normalize_run_context_warnings(warnings)
    ]
