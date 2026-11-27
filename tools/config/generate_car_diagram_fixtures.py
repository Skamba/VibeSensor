"""Render the UI tests' car-diagram fixtures from the server's diagram layout.

History draws the car diagram the History API sends, laid out by
``vibesensor.report.car_diagram``. The UI tests mock that API, so they take
their diagrams from here (``apps/ui/tests/generated/car_diagram_layouts.ts``,
written by ``make sync-contracts``) instead of hand-placing shapes.
"""

from __future__ import annotations

import dataclasses
import json

from vibesensor.report.car_diagram import (
    APP_LABEL_FONT_MM,
    DIAGRAM_POSITIONS,
    car_diagram_layout,
)
from vibesensor.report.view_model import CarDiagram, DiagramMarker

_HEADER = (
    "// Generated from vibesensor.report.car_diagram (tools/config/generate_car_diagram_fixtures.py)\n"
    "// Do not edit manually; run make sync-contracts\n\n"
)


def _cases() -> dict[str, CarDiagram]:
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


def render_car_diagram_fixtures_module() -> str:
    layouts = {
        name: dataclasses.asdict(
            car_diagram_layout(diagram, label_font_mm=APP_LABEL_FONT_MM)
        )
        for name, diagram in _cases().items()
    }
    return (
        _HEADER
        + 'import type { components } from "../../src/generated/http_api_contracts";\n\n'
        + 'type Diagram = components["schemas"]["HistoryOwnerDiagramResponse"];\n\n'
        + "/** History's car diagrams, as the History API sends them. */\n"
        + "export const CAR_DIAGRAM_LAYOUTS = "
        + json.dumps(layouts, indent=2)
        + " satisfies Record<string, Diagram>;\n"
    )
