"""Rendered PDF per verdict variant: pages, the texts a reader looks for, no stray placeholders."""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from copy import deepcopy
from io import BytesIO
from itertools import combinations
from typing import Any

import pytest
from pypdf import PdfReader
from reportlab.lib.rl_accel import fp_str
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from test_support.analysis import run_analysis
from test_support.core import ALL_WHEEL_SENSORS
from test_support.report_rendering import report_pdf_for, report_view_for
from test_support.synthetic_samples import make_fault_samples, make_noise_samples

from vibesensor.analysis.mount_tilt import LooseMount, loose_mount_warnings
from vibesensor.report import pdf as report_pdf
from vibesensor.report.car_diagram import DIAGRAM_POSITIONS
from vibesensor.report.pdf import render_report_pdf
from vibesensor.report.pdf_text import text_lines, text_width
from vibesensor.report.view_model import CarDiagram, DiagramMarker
from vibesensor.summary.warning_fields import summary_warning_payloads

_FORBIDDEN = ("None", "nan", "{", "}", "_i18n_key")


def _pages(pdf: bytes) -> list[str]:
    return [page.extract_text() or "" for page in PdfReader(BytesIO(pdf)).pages]


def _passing(summary: dict[str, Any]) -> dict[str, Any]:
    summary = deepcopy(summary)
    summary["warnings"] = []
    for check in summary["run_suitability"]:
        check["state"] = "pass"
    return summary


_WHEEL = run_analysis(make_fault_samples(fault_sensor="front-left", sensors=ALL_WHEEL_SENSORS))
_HEALTHY = run_analysis(make_noise_samples(sensors=ALL_WHEEL_SENSORS, n_samples=30))


def _variant(**diagnosis: Any) -> dict[str, Any]:
    summary = deepcopy(_WHEEL)
    summary["diagnosis"].update(diagnosis)
    return summary


def _felt_row(source: str, codes: list[str], level_mg: float, **row: Any) -> dict[str, Any]:
    return {
        "finding_id": "F001",
        "source": source,
        "order_codes": codes,
        "level_mg": level_mg,
        "share": None,
        "speed_min_kmh": 40.0,
        "speed_max_kmh": 120.0,
        "severity": None,
        "workshop_mg": 25.0,
        "normal_mg": None,
        **row,
    }


_SWEPT_LOCATIONS = (
    "Front Left Wheel",
    "Rear Left Wheel",
    "Front Right Wheel",
    "Rear Right Wheel",
    "Driver Seat",
)

# Felt at the driver seat, and swept from 40 to 120 km/h at five locations
# (the chart draws the four strongest).
_FELT_AND_SWEEP = _variant(
    felt={
        "reference": "Driver Seat",
        "fallback": None,
        "causes": [
            _felt_row("wheel/tire", ["T1", "T2"], 60.0, share=0.8, severity="workshop"),
            _felt_row(
                "driveline",
                ["P1"],
                12.0,
                share=0.2,
                severity="below_workshop",
                finding_id="F002",
            ),
            _felt_row("engine", ["E2"], 0.0, finding_id="F003", workshop_mg=12.0, normal_mg=2.0),
        ],
    },
    amplitude_vs_speed=[
        {"speed_kmh": float(kmh), "location": location, "amplitude_mg": 50.0 - 10 * i + kmh / 10}
        for i, location in enumerate(_SWEPT_LOCATIONS)
        for kmh in (40, 60, 80, 100, 120)
    ],
)


_CASES: dict[str, tuple[dict[str, Any], tuple[str, ...], tuple[str, ...]]] = {
    "healthy": (
        _HEALTHY,
        ("No significant vibration found", "What this test covered", "Not covered"),
        ("No vibration that follows wheel, propshaft or engine speed was found.",),
    ),
    "wheel": (
        _WHEEL,
        ("Likely cause: a wheel or tire problem at the front-left wheel", "Check the fix"),
        ("T1 - once per wheel turn", "Road-force all four", "Amplitude at T1 per location"),
    ),
    "driveline": (
        _variant(
            source="driveline", order_code="P1", zone="rear_axle", confidence_level="moderate"
        ),
        ("near the rear axle", "CHEAP CHECK FIRST", "shift to neutral"),
        ("Measure the driveline working angles.",),
    ),
    "engine": (
        _variant(source="engine", order_code="E2", zone="engine_bay", confidence_level="strong"),
        ("Likely cause: the engine or its mounts (the engine bay)",),
        ("Inspect the engine and gearbox mounts.",),
    ),
    "felt_and_sweep": (
        _FELT_AND_SWEEP,
        ("Likely cause: a wheel or tire problem at the front-left wheel",),
        (
            "What the driver feels: levels at the driver seat",
            "Wheels/tires (T1, T2) 60 mg 80 % At workshop level 25 mg",
            "Driveline (P1) 12 mg 20 % Below workshop level 25 mg",
            "Engine (E2) not measurable - - 12 mg (normal up to 2.0 mg)",
        ),
    ),
    "weak": (
        _variant(
            verdict="weak_evidence",
            confidence_level="weak",
            zone="front_axle",
            weak_reasons=["spread_across_locations"],
        ),
        ("Not enough evidence to name a cause", "Best guess, not confirmed", "Record the test"),
        ("Don't replace parts based on this report alone",),
    ),
}


@pytest.mark.parametrize("variant", sorted(_CASES))
def test_variant_pages_carry_owner_and_workshop_text(variant: str) -> None:
    summary, owner_texts, workshop_texts = _CASES[variant]
    pages = _pages(report_pdf_for(summary))

    assert len(pages) in (2, 3)
    owner_page = " ".join(pages[0].split())
    workshop_page = " ".join(pages[1].split())
    for text in owner_texts:
        assert text in owner_page, (text, owner_page)
    for text in workshop_texts:
        assert text in workshop_page, (text, workshop_page)
    assert "For the workshop" in workshop_page
    assert "Test conditions" in workshop_page
    for page in pages:
        for token in _FORBIDDEN:
            assert token not in page.split(), (token, page)
    assert "%" not in owner_page


def test_all_checks_passed_collapses_quality_into_the_footer() -> None:
    pages = _pages(report_pdf_for(_passing(_WHEEL)))

    assert len(pages) == 2
    assert "All data checks passed" in pages[1]
    assert "Page 2 of 2" in pages[1]


def test_a_quality_warning_adds_the_data_quality_page() -> None:
    summary = _passing(_WHEEL)
    summary["warnings"] = [
        {
            "code": "raw_replay_coverage_incomplete",
            "severity": "warn",
            "applies_to": "raw_capture",
            "title": {"_i18n_key": "RUN_CONTEXT_WARNING_RAW_REPLAY_INCOMPLETE_TITLE"},
        }
    ]
    pages = _pages(report_pdf_for(summary))

    assert len(pages) == 3
    assert "Data quality and traceability" in pages[2]
    assert "Part of the raw sensor data was missing" in " ".join(pages[2].split())
    assert "Page 3 of 3" in pages[2]


def _page_one_fills(pdf: bytes) -> str:
    return PdfReader(BytesIO(pdf)).pages[0].get_contents().get_data().decode("latin-1")


def test_a_clean_run_with_a_loose_sensor_draws_its_verdict_box_amber() -> None:
    """A loose sensor can hide a fault: page 1 is not drawn as all clear."""
    loose = _passing(_HEALTHY)
    loose["warnings"] = summary_warning_payloads(
        loose_mount_warnings([LooseMount("sensor-rl", "Rear Left Wheel", 12.4)])
    )
    amber, green = (
        f"{fp_str(*color.rgb())} rg" for color in (report_pdf.WARN_SOFT, report_pdf.GOOD_SOFT)
    )

    clean_page, loose_page = (_page_one_fills(report_pdf_for(s)) for s in (_HEALTHY, loose))
    assert green in clean_page
    assert amber not in clean_page
    assert amber in loose_page
    assert green not in loose_page


@pytest.mark.parametrize(
    ("lang", "check_text", "summaries_clause"),
    [
        (
            "en",
            "The raw capture did not cover the whole run",
            "those moments were analyzed from the stored summaries",
        ),
        (
            "nl",
            "De ruwe opname dekte niet de hele meting",
            "die momenten zijn uit de opgeslagen samenvattingen geanalyseerd",
        ),
    ],
)
def test_incomplete_raw_capture_is_stated_once(
    lang: str, check_text: str, summaries_clause: str
) -> None:
    """The frame-integrity row already says it; the matching warning line is not repeated."""
    summary = _passing(_WHEEL)
    for check in summary["run_suitability"]:
        if check["check_key"] == "SUITABILITY_CHECK_FRAME_INTEGRITY":
            check["state"] = "warn"
            check["explanation"] = {
                "_i18n_key": "SUITABILITY_FRAME_INTEGRITY_REPLAY_WARN",
                "total_dropped": 0,
                "total_overflow": 0,
                "replay_incomplete": 1,
                "replay_partial": 152,
                "replay_missing": 0,
                "replay_gaps": 8,
                "replay_overlaps": 11,
            }
    summary["warnings"] = [
        {
            "code": "raw_replay_coverage_incomplete",
            "severity": "warn",
            "applies_to": "raw_replay",
            "title": {"_i18n_key": "RUN_CONTEXT_WARNING_RAW_REPLAY_INCOMPLETE_TITLE"},
        }
    ]

    quality_page = " ".join(_pages(report_pdf_for(summary, lang=lang))[2].split())

    assert check_text in quality_page
    assert quality_page.count(summaries_clause) == 1


def test_dutch_pdf_is_dutch() -> None:
    pages = _pages(report_pdf_for(_WHEEL, lang="nl"))
    text = " ".join(" ".join(pages).split())

    assert "VibeSensor-trillingsrapport" in text
    assert "Waarschijnlijke oorzaak" in text
    assert "Voor de werkplaats" in text
    assert "Likely cause" not in text


def test_charts_move_to_page_three_when_the_workshop_page_is_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pretend the charts need more room than page 2 has left.
    monkeypatch.setattr(report_pdf, "_CHART_MIN_H", 10_000.0)

    pages = _pages(report_pdf_for(_passing(_WHEEL)))

    assert len(pages) == 3
    assert "What to ask the shop" in pages[1]
    assert "Recurring peaks at" not in pages[1]
    assert "Recurring peaks at" in pages[2]
    assert "All data checks passed" in pages[2]
    assert "Data quality and traceability" not in pages[2]


@pytest.mark.parametrize(
    ("speed_unit", "x_ticks"),
    [
        ("kmh", ["40", "60", "80", "100", "120", "km/h"]),
        ("mps", ["10", "15", "20", "25", "30", "35", "40", "m/s"]),
    ],
)
def test_the_speed_chart_plots_the_four_strongest_locations_in_the_report_unit(
    speed_unit: str, x_ticks: list[str]
) -> None:
    pdf = render_report_pdf(report_view_for(_passing(_FELT_AND_SWEEP), speed_unit=speed_unit))

    # Compare whitespace-normalised text: pypdf 7.2+ joins labels on one baseline (the
    # x ticks, the legend entries) into one line, where earlier releases split them.
    text = " ".join(" ".join(_pages(pdf)).split())
    chart = text.split("T1 amplitude vs speed ", 1)[1].split(" All data checks passed", 1)[0]
    axes, legend = chart.split(" mg ", 1)
    assert axes.startswith(" ".join(x_ticks) + " ")
    # Exactly these four, in order: the fifth location (driver seat) is left out.
    assert legend == "front-left wheel rear-left wheel front-right wheel rear-right wheel"


_REAR_CLUSTER = (
    "rear_left_seat",
    "rear_center_seat",
    "rear_right_seat",
    "rear_subframe",
    "trunk",
    "rear_left_wheel",
    "rear_right_wheel",
)


def _diagram_label_boxes(codes: Sequence[str]) -> list[tuple[str, float, float, float, float]]:
    """Draw the car diagram with a sensor at each of *codes* and read back each label's box.

    The boxes come from the text the PDF draws (its position, font and size),
    with the widest level a label shows and markers of every size side by side.
    """
    markers = tuple(
        DiagramMarker(
            code=code,
            label=code,
            value=f"{1000 + index} mg",
            ratio=(index % 3) / 2,
            strongest=not index,
        )
        for index, code in enumerate(codes)
    )
    buffer = BytesIO()
    canvas = Canvas(buffer, pagesize=(70 * report_pdf.MM, 120 * report_pdf.MM))
    report_pdf._car_diagram(
        canvas,
        CarDiagram(zone=None, markers=markers, front_label="FRONT"),
        4 * report_pdf.MM,
        116 * report_pdf.MM,
    )
    canvas.save()
    boxes: list[tuple[str, float, float, float, float]] = []

    def visit(text: str, cm: list[float], tm: list[float], font: Any, size: float) -> None:
        if not text.strip().endswith("mg"):
            return
        # An embedded subset is named "ABCDEF+DejaVuSans-Bold".
        face = str(font["/BaseFont"]).lstrip("/").partition("+")[2]
        name = {"DejaVuSans": report_pdf.FONT, "DejaVuSans-Bold": report_pdf.BOLD}[face]
        x, y = tm[4] * cm[0] + cm[4], tm[5] * cm[3] + cm[5]
        width = stringWidth(text.strip(), name, size)
        # Digits reach from the baseline to the cap height.
        boxes.append((text.strip(), x, y, x + width, y + 0.72 * size))

    PdfReader(buffer).pages[0].extract_text(visitor_text=visit)
    return boxes


def _overlapping(boxes: list[tuple[str, float, float, float, float]]) -> list[tuple[str, str]]:
    return [
        (a[0], b[0])
        for index, a in enumerate(boxes)
        for b in boxes[index + 1 :]
        if a[1] < b[3] and b[1] < a[3] and a[2] < b[4] and b[2] < a[4]
    ]


@pytest.mark.parametrize(
    "codes",
    [
        tuple(DIAGRAM_POSITIONS),
        *(
            subset
            for size in range(2, len(_REAR_CLUSTER) + 1)
            for subset in combinations(_REAR_CLUSTER, size)
        ),
    ],
    ids=lambda codes: "+".join(code.removesuffix("_seat") for code in codes),
)
def test_diagram_labels_never_overlap(codes: tuple[str, ...]) -> None:
    boxes = _diagram_label_boxes(codes)
    assert len(boxes) == len(codes)
    assert _overlapping(boxes) == []


@pytest.mark.parametrize(
    "names",
    [
        pytest.param(("Датчик салона", "Łódź probe"), id="cyrillic-polish"),
        pytest.param(("后座传感器", "運転席センサー", "뒷좌석 센서"), id="cjk"),
    ],
)
def test_a_sensor_name_outside_latin_1_is_written_as_typed(names: tuple[str, ...]) -> None:
    summary = run_analysis(make_noise_samples(sensors=[*ALL_WHEEL_SENSORS, *names], n_samples=30))

    text = " ".join(" ".join(_pages(report_pdf_for(summary))).split())

    for name in names:
        assert name in text


def test_a_name_in_a_script_the_report_cannot_shape_never_breaks_the_report() -> None:
    """Thai and the Indic scripts are unsupported (no shaping engine); the rest still prints."""
    unsupported = ("เซ็นเซอร์หลัง", "पीछे का सेंसर")
    summary = run_analysis(
        make_noise_samples(sensors=[*ALL_WHEEL_SENSORS, *unsupported, "Rear seat"], n_samples=30)
    )

    pages = _pages(report_pdf_for(summary))

    text = " ".join(" ".join(pages).split())
    assert "Rear seat" in text
    assert len(pages) >= 2


def test_cjk_text_is_never_drawn_in_a_font_without_it() -> None:
    # Each name shows twice: in the sensor positions and in the amplitude table.
    names = ("后座传感器", "運転席センサー", "뒷좌석센서")
    summary = run_analysis(
        make_fault_samples(fault_sensor="front-left", sensors=[*ALL_WHEEL_SENSORS, *names])
    )
    drawn: list[tuple[str, str]] = []

    def visit(text: str, _cm: Any, _tm: Any, font: Any, _size: float) -> None:
        if font is not None and text.strip():
            drawn.append((text, str(font["/BaseFont"])))

    for page in PdfReader(BytesIO(report_pdf_for(summary))).pages:
        page.extract_text(visitor_text=visit)

    def is_cjk(char: str) -> bool:
        return unicodedata.name(char, "").startswith(("CJK", "HIRAGANA", "KATAKANA", "HANGUL"))

    cjk = [(text, font) for text, font in drawn if any(map(is_cjk, text))]
    assert all("DejaVu" not in font for _, font in cjk), cjk
    for name in names:
        assert sum(name in text for text, _ in cjk) == 2, (name, cjk)


@pytest.mark.parametrize(
    "long_name", ["Achterbankmiddenzitplaatssensorbevestiging", "后排中间座椅下方的振动传感器"]
)
@pytest.mark.parametrize("lang", ["en", "nl"])
@pytest.mark.parametrize("variant", sorted(_CASES))
def test_every_table_line_fits_its_column(
    monkeypatch: pytest.MonkeyPatch, variant: str, lang: str, long_name: str
) -> None:
    """A word wider than its column ran into the next one ("Aanwezig")."""
    tables: list[tuple[Any, ...]] = []
    draw_table = report_pdf._table

    def recording_table(canvas, header, rows, x, y, columns, **kwargs):  # type: ignore[no-untyped-def]
        tables.append((header, rows, columns, kwargs.get("size", 8)))
        return draw_table(canvas, header, rows, x, y, columns, **kwargs)

    monkeypatch.setattr(report_pdf, "_table", recording_table)
    summary = deepcopy(_CASES[variant][0])
    for row in summary["diagnosis"].get("location_amplitudes") or []:
        row["location"] = long_name
        break
    report_pdf_for(summary, lang=lang)

    assert tables
    pad = 1.6 * report_pdf.MM
    for header, rows, columns, size in tables:
        for index, cells in enumerate([header, *rows]):
            for cell, column in zip(cells, columns, strict=True):
                font = report_pdf.BOLD if index == 0 or column.bold else report_pdf.FONT
                lines = text_lines(cell, font, size, column.width - 2 * pad)
                assert "".join(lines).replace(" ", "") == cell.replace(" ", "")
                for line in lines:
                    assert text_width(line, font, size) <= column.width - 2 * pad, line
                if index == 0:  # the report's own headings are never broken mid-word
                    for word in cell.split():
                        assert text_width(word, font, size) <= column.width - 2 * pad


def test_hebrew_and_arabic_names_read_right_to_left_with_joined_letters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hebrew = "חיישן 12 קדמי"  # "sensor 12 front"
    arabic = "سلام حساس"
    summary = run_analysis(
        make_fault_samples(fault_sensor="front-left", sensors=[*ALL_WHEEL_SENSORS, hebrew, arabic])
    )
    # PDF puts glyphs on the page left to right as drawn, so record what is drawn.
    drawn: list[str] = []
    draw_string = Canvas.drawString

    def recording_draw_string(canvas: Canvas, x: float, y: float, text: str, *args: Any) -> None:
        drawn.append(text)
        draw_string(canvas, x, y, text, *args)

    monkeypatch.setattr(Canvas, "drawString", recording_draw_string)
    pdf = report_pdf_for(summary)

    # Right to left, the number still read left to right.
    assert "ימדק 12 ןשייח" in drawn
    # Each letter in its joined form: hah initial, seen medial, alef final,
    # seen alone; seen initial, the lam-alef ligature final, meem alone.
    assert "\ufeb1\ufe8e\ufeb4\ufea3 \ufee1\ufefc\ufeb3" in drawn
    # Text taken out of the PDF reads in logical order again.
    text = " ".join(" ".join(_pages(pdf)).split())
    assert "חיישן" in text
    assert "\ufeb3\ufefc\ufee1 \ufea3\ufeb4\ufe8e\ufeb1" in text
