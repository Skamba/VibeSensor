"""The report's top-view car diagram, laid out once for the PDF and for History.

``car_diagram_layout`` turns the view model's ``CarDiagram`` (the zone and a
level per sensor) into shapes in the diagram's millimetres, y down from the top
of its 62 x 112 mm box: the body, windows, wheels, the highlighted zone, a
circle per sensor sized by its level, and each level's label in a column beside
the car with a leader line where it does not sit at its wheel. The PDF
(``pdf.py``) draws it at the PDF's label size; the History API sends it at the
app's (``APP_LABEL_FONT_MM``), and the app draws it as SVG without placing
anything itself.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from vibesensor.domain.locations import WHEEL_LOCATION_CODES

if TYPE_CHECKING:
    from vibesensor.report.owner_page import CarDiagram

__all__ = [
    "APP_LABEL_FONT_MM",
    "DIAGRAM_POSITIONS",
    "CarDiagramLayout",
    "DiagramBox",
    "DiagramLeader",
    "DiagramMarkerLayout",
    "DiagramText",
    "DiagramWheel",
    "car_diagram_layout",
]

DIAGRAM_W_MM = 62.0
DIAGRAM_H_MM = 112.0
# The body is 52% of the box's width, with 9 mm above it and 9 mm below.
_BODY_W = DIAGRAM_W_MM * 0.52
_BODY_H = DIAGRAM_H_MM - 18
_BODY_X = (DIAGRAM_W_MM - _BODY_W) / 2
_BODY_Y = 9.0
# History draws the levels at this size (in the diagram's millimetres, about
# 12-13 px at the diagram's usual width); the PDF at 7 pt.
APP_LABEL_FONT_MM = 3.7
# Label rows are this many font sizes apart.
_LABEL_LINE_HEIGHT = 1.3
# Label columns start this far out from the body's sides, clear of a wheel
# marker at its largest (it reaches 0.8 mm past the body).
_LABEL_PAD_MM = 1.5
# A leader that passes this close to another marker reads as pointing at it.
_LEADER_CLEARANCE_MM = 0.4
# A leader stops this short of its label's text.
_LEADER_GAP_MM = 0.6
# How far (in label rows) a centre-line marker's label may move up or down to
# find a leader that passes no other marker.
_LABEL_SEARCH_ROWS = 6
# Label centres stay between these heights.
_LABEL_LOW_MM = 7.0
_LABEL_HIGH_MM = DIAGRAM_H_MM - 2

# Normalized (x, y from the front) positions on a top-view car.
DIAGRAM_POSITIONS: dict[str, tuple[float, float]] = {
    "front_left_wheel": (0.10, 0.20),
    "front_right_wheel": (0.90, 0.20),
    "rear_left_wheel": (0.10, 0.80),
    "rear_right_wheel": (0.90, 0.80),
    "engine_bay": (0.50, 0.13),
    "front_subframe": (0.50, 0.25),
    "transmission": (0.50, 0.34),
    "driveshaft_tunnel": (0.50, 0.52),
    "driver_seat": (0.32, 0.45),
    "front_passenger_seat": (0.68, 0.45),
    "rear_left_seat": (0.30, 0.64),
    "rear_center_seat": (0.50, 0.66),
    "rear_right_seat": (0.70, 0.64),
    "rear_subframe": (0.50, 0.76),
    "trunk": (0.50, 0.90),
}
# Zone rectangles (x0, y0, x1, y1) in the same normalized space.
_ZONE_RECTS: dict[str, tuple[float, float, float, float]] = {
    "engine_bay": (0.14, 0.04, 0.86, 0.27),
    "driveshaft_tunnel": (0.42, 0.28, 0.58, 0.80),
    "transmission": (0.36, 0.27, 0.64, 0.40),
    "front_axle": (0.14, 0.16, 0.86, 0.24),
    "rear_axle": (0.14, 0.76, 0.86, 0.84),
}
_ZONE_WHEELS: dict[str, frozenset[str]] = {
    "front_axle": frozenset({"front_left_wheel", "front_right_wheel"}),
    "rear_axle": frozenset({"rear_left_wheel", "rear_right_wheel"}),
    "all_wheels": WHEEL_LOCATION_CODES,
}

type _Side = Literal["left", "right"]
type _Circle = tuple[float, float, float]
type _Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class DiagramBox:
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class DiagramWheel:
    code: str
    x: float
    y: float
    width: float
    height: float
    highlighted: bool


@dataclass(frozen=True, slots=True)
class DiagramText:
    """Where a level is drawn: ``x`` is its edge next to the car, ``y`` its baseline."""

    x: float
    y: float
    anchor: Literal["start", "end"]


@dataclass(frozen=True, slots=True)
class DiagramLeader:
    x1: float
    y1: float
    x2: float
    y2: float


@dataclass(frozen=True, slots=True)
class DiagramMarkerLayout:
    """One sensor: a circle sized by its level, and the level beside the car.

    ``text`` is ``None`` on a run that found no vibration, which shows only
    where the sensors were; ``leader`` is ``None`` when the level sits at its wheel.
    """

    code: str
    label: str
    value: str
    cx: float
    cy: float
    r: float
    strongest: bool
    text: DiagramText | None
    leader: DiagramLeader | None


@dataclass(frozen=True, slots=True)
class CarDiagramLayout:
    """The car diagram in millimetres, y down from the top of its box."""

    width: float
    height: float
    front_label: str
    label_font_mm: float
    body: DiagramBox
    body_radius: float
    windows: tuple[DiagramBox, ...]
    # The highlighted area, when the zone is one.
    zone: DiagramBox | None
    wheels: tuple[DiagramWheel, ...]
    markers: tuple[DiagramMarkerLayout, ...]


@dataclass(frozen=True, slots=True)
class _Label:
    """Where one marker's level label goes: ``x`` is its edge next to the car."""

    x: float
    y: float
    side: _Side
    leader: bool


def _point(nx: float, ny: float) -> _Point:
    return _BODY_X + nx * _BODY_W, _BODY_Y + ny * _BODY_H


def _box(x0: float, y0: float, x1: float, y1: float) -> DiagramBox:
    (px0, py0), (px1, py1) = _point(x0, y0), _point(x1, y1)
    return DiagramBox(x=px0, y=py0, width=px1 - px0, height=py1 - py0)


def car_diagram_layout(diagram: CarDiagram, *, label_font_mm: float) -> CarDiagramLayout:
    """Lay out *diagram* with its levels drawn *label_font_mm* tall.

    A location the diagram has no place for is left out.
    """
    zone = diagram.zone or ""
    highlighted = _ZONE_WHEELS.get(zone, frozenset({zone}))
    placed = [marker for marker in diagram.markers if marker.code in DIAGRAM_POSITIONS]
    circles: dict[str, _Circle] = {}
    for marker in placed:
        cx, cy = _point(*DIAGRAM_POSITIONS[marker.code])
        ratio = marker.ratio if marker.ratio is not None else 0.0
        circles[marker.code] = (cx, cy, 1.6 + 2.4 * max(0.0, min(1.0, ratio)))
    # A run that found no vibration sends no levels: no label column to lay out.
    labels = _diagram_labels(
        {marker.code: circles[marker.code] for marker in placed if marker.value},
        pitch=label_font_mm * _LABEL_LINE_HEIGHT,
    )
    markers: list[DiagramMarkerLayout] = []
    for marker in placed:
        cx, cy, r = circles[marker.code]
        label = labels.get(marker.code)
        left = label is not None and label.side == "left"
        markers.append(
            DiagramMarkerLayout(
                code=marker.code,
                label=marker.label,
                value=marker.value,
                cx=cx,
                cy=cy,
                r=r,
                strongest=marker.strongest,
                # The digits' middle sits on the label's centre line.
                text=(
                    DiagramText(
                        x=label.x,
                        y=label.y + label_font_mm * 0.35,
                        anchor="end" if left else "start",
                    )
                    if label is not None
                    else None
                ),
                leader=(
                    DiagramLeader(
                        x1=cx,
                        y1=cy,
                        x2=label.x + (_LEADER_GAP_MM if left else -_LEADER_GAP_MM),
                        y2=label.y,
                    )
                    if label is not None and label.leader
                    else None
                ),
            )
        )
    wheels = []
    for code, position in DIAGRAM_POSITIONS.items():
        if code not in WHEEL_LOCATION_CODES:
            continue
        cx, cy = _point(*position)
        wheels.append(
            DiagramWheel(
                code=code,
                x=cx - 2.2,
                y=cy - 5,
                width=4.4,
                height=10,
                highlighted=code in highlighted,
            )
        )
    zone_rect = _ZONE_RECTS.get(zone)
    return CarDiagramLayout(
        width=DIAGRAM_W_MM,
        height=DIAGRAM_H_MM,
        front_label=diagram.front_label,
        label_font_mm=label_font_mm,
        body=DiagramBox(x=_BODY_X, y=_BODY_Y, width=_BODY_W, height=_BODY_H),
        body_radius=_BODY_W * 0.28,
        # Windscreen and rear window.
        windows=(_box(0.18, 0.30, 0.82, 0.37), _box(0.2, 0.74, 0.8, 0.79)),
        zone=_box(*zone_rect) if zone_rect is not None else None,
        wheels=tuple(wheels),
        markers=tuple(markers),
    )


def _stack(desired: Sequence[float], pitch: float) -> list[float]:
    """Centres as close to the sorted *desired* ones as allowed with *pitch* between them."""
    ys: list[float] = []
    for want in desired:
        ys.append(max(want, _LABEL_LOW_MM, ys[-1] + pitch if ys else _LABEL_LOW_MM))
    if ys and ys[-1] > _LABEL_HIGH_MM:
        ys[-1] = _LABEL_HIGH_MM
        for index in range(len(ys) - 2, -1, -1):
            ys[index] = min(ys[index], ys[index + 1] - pitch)
    return ys


def _passes_near(start: _Point, end: _Point, circle: _Circle) -> bool:
    """Whether the segment *start*-*end* passes within the clearance of *circle*."""
    (x0, y0), (x1, y1), (cx, cy, r) = start, end, circle
    dx, dy = x1 - x0, y1 - y0
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((cx - x0) * dx + (cy - y0) * dy) / length2))
    px, py = x0 + t * dx - cx, y0 + t * dy - cy
    return px * px + py * py < (r + _LEADER_CLEARANCE_MM) ** 2


def _segments_cross(a: tuple[_Point, _Point], b: tuple[_Point, _Point]) -> bool:
    def turn(p: _Point, q: _Point, r: _Point) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    (p1, p2), (p3, p4) = a, b
    return (turn(p3, p4, p1) * turn(p3, p4, p2) < 0) and (turn(p1, p2, p3) * turn(p1, p2, p4) < 0)


def _diagram_labels(circles: dict[str, _Circle], *, pitch: float) -> dict[str, _Label]:
    """Place each marker's label in a column beside the car, so no two overlap.

    *circles* maps a location code to its marker ``(cx, cy, r)``. A marker on
    the left or right half gets its label on that side, at its own height when
    that is free. A marker on the centre line gets its label on the side, and
    as close to its own height, where its leader passes no other marker and
    crosses no other leader (else the fewest), then on the side with fewer
    labels. Labels stack top to bottom at least *pitch* apart.
    """
    edge = {"left": _BODY_X - _LABEL_PAD_MM, "right": _BODY_X + _BODY_W + _LABEL_PAD_MM}
    mid = _BODY_X + _BODY_W / 2
    columns: dict[_Side, list[str]] = {"left": [], "right": []}
    wanted = {code: cy for code, (_cx, cy, _r) in circles.items()}
    centre: list[str] = []
    for code, (cx, _cy, _r) in circles.items():
        if abs(cx - mid) < 0.01:
            centre.append(code)
        else:
            columns["left" if cx < mid else "right"].append(code)

    def place(side: _Side, codes: list[str]) -> dict[str, _Label]:
        ordered = sorted(codes, key=lambda code: (wanted[code], code))
        ys = _stack([wanted[code] for code in ordered], pitch)
        return {
            code: _Label(
                x=edge[side],
                y=y,
                side=side,
                leader=not code.endswith("_wheel") or abs(y - circles[code][1]) > 0.3,
            )
            for code, y in zip(ordered, ys, strict=True)
        }

    def clashes(labels: dict[str, _Label]) -> int:
        leaders = {
            code: (circles[code][:2], (label.x, label.y))
            for code, label in labels.items()
            if label.leader
        }
        passes = sum(
            _passes_near(*leader, circles[other])
            for code, leader in leaders.items()
            for other in circles
            if other != code
        )
        segments = list(leaders.values())
        crossings = sum(
            _segments_cross(a, b) for index, a in enumerate(segments) for b in segments[index + 1 :]
        )
        return passes + crossings

    sides: tuple[_Side, _Side] = ("left", "right")
    for code in sorted(centre, key=lambda code: (circles[code][1], code)):
        cy = circles[code][1]
        options: list[tuple[int, int, int, _Side, float]] = []
        for side in sides:
            for rows in range(-_LABEL_SEARCH_ROWS, _LABEL_SEARCH_ROWS + 1):
                wanted[code] = cy + rows * pitch
                cost = clashes(place(side, [*columns[side], code]))
                options.append((cost, abs(rows), len(columns[side]), side, wanted[code]))
        _cost, _rows, _count, chosen, wanted[code] = min(options)
        columns[chosen].append(code)
    return {**place("left", columns["left"]), **place("right", columns["right"])}
