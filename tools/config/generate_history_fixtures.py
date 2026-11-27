"""Render the UI tests' History fixtures from the server code that builds them.

History draws the car diagram and the workshop checks the History API sends,
built by ``vibesensor.report.car_diagram`` and ``vibesensor.report.view_model``.
The UI tests mock that API, so they take those parts from here
(``apps/ui/tests/generated/history_fixtures.ts``, written by
``make sync-contracts``) instead of hand-writing shapes and wording.
"""

from __future__ import annotations

import dataclasses
import json
from typing import cast

from vibesensor.report.car_diagram import (
    APP_LABEL_FONT_MM,
    DIAGRAM_POSITIONS,
    car_diagram_layout,
)
from vibesensor.report.view_model import CarDiagram, DiagramMarker, build_history_checks
from vibesensor.summary.contracts import AnalysisSummary

_HEADER = (
    "// Generated from vibesensor.report (tools/config/generate_history_fixtures.py)\n"
    "// Do not edit manually; run make sync-contracts\n\n"
)


def _diagrams() -> dict[str, CarDiagram]:
    every_location = tuple(DIAGRAM_POSITIONS)
    return {
        # A front-left wheel fault, felt faintly in the boot.
        "wheelFault": CarDiagram(
            zone="front_left_wheel",
            front_label="FRONT",
            markers=(
                DiagramMarker(
                    "front_left_wheel", "front-left wheel", "118 mg", 1.0, True
                ),
                DiagramMarker("trunk", "boot", "2.3 mg", 0.02, False),
            ),
        ),
        # Nothing found: where the sensor was, with no level.
        "noVibration": CarDiagram(
            zone=None,
            front_label="FRONT",
            markers=(
                DiagramMarker("front_left_wheel", "front-left wheel", "", None, False),
            ),
        ),
        # A sensor at every location the diagram has, of mixed sizes.
        "everyLocation": CarDiagram(
            zone="rear_axle",
            front_label="FRONT",
            markers=tuple(
                DiagramMarker(
                    code,
                    code,
                    f"{10 + index * 7.3:.1f} mg",
                    (index % 3) / 2,
                    index == 12,
                )
                for index, code in enumerate(every_location)
            ),
        ),
    }


# A front-left wheel fault (the UI tests' default diagnosis): the wheel order was
# found, the propshaft's ruled out, and the engine not testable without RPM.
_WHEEL_FAULT_DIAGNOSIS = {
    "source_checks": [
        {"source": "wheel/tire", "status": "candidate", "reason": None},
        {"source": "driveline", "status": "ruled_out", "reason": "no_matching_order"},
        {"source": "engine", "status": "not_testable", "reason": "no_engine_reference"},
    ],
    "conditions": {
        "fuel_type": None,
        "propshaft": None,
        "drive_layout": None,
        "rpm_source": "none",
        "engine_profile": None,
        "engine_orders": [],
        "tire_circumference_m": 1.984,
        "tire_provenance": "user_confirmed",
        "final_drive_ratio": None,
        "final_drive_provenance": "missing",
        "gear_ratio": None,
        "gear_ratio_provenance": "missing",
    },
}


def render_history_fixtures_module() -> str:
    layouts = {
        name: dataclasses.asdict(
            car_diagram_layout(diagram, label_font_mm=APP_LABEL_FONT_MM)
        )
        for name, diagram in _diagrams().items()
    }
    analysis = cast(AnalysisSummary, {"diagnosis": _WHEEL_FAULT_DIAGNOSIS})
    checks = {
        lang: dataclasses.asdict(build_history_checks(analysis, lang=lang))
        for lang in ("en", "nl")
    }
    return (
        _HEADER
        + 'import type { components } from "../../src/generated/http_api_contracts";\n\n'
        + 'type Diagram = components["schemas"]["HistoryOwnerDiagramResponse"];\n'
        + 'type Checks = components["schemas"]["HistoryChecksResponse"];\n\n'
        + "/** History's car diagrams, as the History API sends them. */\n"
        + "export const CAR_DIAGRAM_LAYOUTS = "
        + json.dumps(layouts, indent=2)
        + " satisfies Record<string, Diagram>;\n\n"
        + "/** The workshop checks of a front-left wheel fault, per language. */\n"
        + "export const WHEEL_FAULT_CHECKS = "
        + json.dumps(checks, indent=2, ensure_ascii=False)
        + ' satisfies Record<"en" | "nl", Checks>;\n'
    )
