"""The car diagram's layout, which the PDF and History both draw."""

from __future__ import annotations

from itertools import combinations
from math import hypot

import pytest

from vibesensor.report.car_diagram import (
    APP_LABEL_FONT_MM,
    DIAGRAM_POSITIONS,
    CarDiagramLayout,
    car_diagram_layout,
)
from vibesensor.report.view_model import CarDiagram, DiagramMarker

_BODY_X = (62 - 62 * 0.52) / 2
_BODY_W = 62 * 0.52
_REAR_CLUSTER = (
    "rear_left_seat",
    "rear_center_seat",
    "rear_right_seat",
    "rear_subframe",
    "trunk",
    "rear_left_wheel",
    "rear_right_wheel",
)
# Every mix of two or more of the rear locations, and all of them together.
_CROWDED = [
    tuple(DIAGRAM_POSITIONS),
    *(
        subset
        for size in range(2, len(_REAR_CLUSTER) + 1)
        for subset in combinations(_REAR_CLUSTER, size)
    ),
]


def _marker(
    code: str, value: str, ratio: float | None, *, strongest: bool = False
) -> DiagramMarker:
    return DiagramMarker(code=code, label=code, value=value, ratio=ratio, strongest=strongest)


def _layout(*markers: DiagramMarker, zone: str | None = None) -> CarDiagramLayout:
    return car_diagram_layout(
        CarDiagram(zone=zone, markers=markers, front_label="FRONT"),
        label_font_mm=APP_LABEL_FONT_MM,
    )


def _crowded(codes: tuple[str, ...], *, ratio: float | None = None) -> CarDiagramLayout:
    """The diagram with a sensor at each of *codes*, of mixed sizes unless *ratio* is given."""
    return _layout(
        *(
            _marker(
                code,
                f"{1000 + index} mg",
                (index % 3) / 2 if ratio is None else ratio,
                strongest=not index,
            )
            for index, code in enumerate(codes)
        )
    )


def test_the_diagram_draws_the_zone_its_wheels_and_a_sized_marker_per_sensor() -> None:
    wheel = _layout(
        _marker("front_left_wheel", "118 mg", 1.0, strongest=True),
        _marker("trunk", "2.3 mg", 0.02),
        zone="front_left_wheel",
    )
    assert wheel.front_label == "FRONT"
    assert wheel.zone is None
    assert [item.code for item in wheel.wheels if item.highlighted] == ["front_left_wheel"]
    front_left, trunk = wheel.markers
    # The body is 52% of a 62 mm box, the wheel at 10% across, 20% down.
    assert front_left.cx == pytest.approx(_BODY_X + 0.1 * _BODY_W)
    assert front_left.cy == pytest.approx(9 + 0.2 * 94)
    assert front_left.r == pytest.approx(4)
    # A wheel's label sits level with it, just outboard of the body: no leader.
    assert front_left.text is not None
    assert front_left.text.x == pytest.approx(_BODY_X - 1.5)
    assert front_left.text.y == pytest.approx(front_left.cy + APP_LABEL_FONT_MM * 0.35)
    assert front_left.text.anchor == "end"
    assert front_left.leader is None
    # A centre-line marker's label goes beside the car, on the emptier side,
    # with a leader to it.
    assert trunk.r == pytest.approx(1.6 + 2.4 * 0.02)
    assert trunk.text is not None
    assert trunk.text.anchor == "start"
    assert trunk.text.x == pytest.approx(_BODY_X + _BODY_W + 1.5)
    assert trunk.leader is not None
    assert (trunk.leader.x1, trunk.leader.y1) == (trunk.cx, trunk.cy)


def test_an_axle_zone_highlights_both_its_wheels_and_unplaced_locations_are_left_out() -> None:
    axle = _layout(_marker("roof_rack", "1 mg", 1.0, strongest=True), zone="rear_axle")
    assert axle.zone is not None
    assert [item.code for item in axle.wheels if item.highlighted] == [
        "rear_left_wheel",
        "rear_right_wheel",
    ]
    assert axle.markers == ()


def test_a_run_that_found_no_vibration_shows_where_its_sensors_were_with_no_level() -> None:
    healthy = _layout(_marker("front_left_wheel", "", None), _marker("trunk", "", None))
    assert len(healthy.markers) == 2
    for marker in healthy.markers:
        assert marker.text is None
        assert marker.leader is None
        assert marker.r == pytest.approx(1.6)


@pytest.mark.parametrize("label_font_mm", [APP_LABEL_FONT_MM, 7 / (72 / 25.4)])
@pytest.mark.parametrize("codes", _CROWDED, ids=lambda codes: "+".join(codes))
def test_no_two_labels_overlap_however_the_sensors_crowd(
    codes: tuple[str, ...], label_font_mm: float
) -> None:
    layout = car_diagram_layout(
        CarDiagram(
            zone=None,
            markers=tuple(
                _marker(code, f"{1000 + index} mg", (index % 3) / 2, strongest=not index)
                for index, code in enumerate(codes)
            ),
            front_label="FRONT",
        ),
        label_font_mm=label_font_mm,
    )
    assert len(layout.markers) == len(codes)
    # A generous box: a full em tall, 0.6 em per character (digits are ~0.55).
    boxes = []
    for marker in layout.markers:
        assert marker.text is not None
        width = len(marker.value) * 0.6 * label_font_mm
        x0 = marker.text.x - width if marker.text.anchor == "end" else marker.text.x
        top = marker.text.y - label_font_mm * 0.35 - label_font_mm / 2
        boxes.append((marker.code, x0, x0 + width, top))
    overlaps = [
        f"{a[0]}/{b[0]}"
        for index, a in enumerate(boxes)
        for b in boxes[index + 1 :]
        if a[1] < b[2]
        and b[1] < a[2]
        and a[3] < b[3] + label_font_mm
        and b[3] < a[3] + label_font_mm
    ]
    assert overlaps == []


def test_a_labels_leader_passes_no_other_sensors_marker() -> None:
    """Each mix of the centre-line markers, with every side marker or none, all at their largest."""
    centre = [code for code, (nx, _ny) in DIAGRAM_POSITIONS.items() if nx == 0.5]
    sides = [code for code in DIAGRAM_POSITIONS if code not in centre]
    mixes = [
        codes
        for size in range(1, len(centre) + 1)
        for chosen in combinations(centre, size)
        for codes in (chosen, (*chosen, *sides))
    ]
    for codes in [*mixes, *_CROWDED]:
        markers = _crowded(codes, ratio=1.0 if codes in mixes else None).markers
        for marker in markers:
            if (leader := marker.leader) is None:
                continue
            dx, dy = leader.x2 - leader.x1, leader.y2 - leader.y1
            for other in markers:
                if other is marker:
                    continue
                t = max(
                    0.0,
                    min(
                        1.0,
                        ((other.cx - leader.x1) * dx + (other.cy - leader.y1) * dy)
                        / (dx * dx + dy * dy),
                    ),
                )
                distance = hypot(leader.x1 + t * dx - other.cx, leader.y1 + t * dy - other.cy)
                assert distance > other.r, (codes, marker.code, other.code)
