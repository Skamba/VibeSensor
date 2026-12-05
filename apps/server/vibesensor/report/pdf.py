"""ReportLab renderer: one function per page, drawing a ``ReportView`` in the bundled DejaVu Sans.

Layout only. Every string and number comes from ``report/view_model.py``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from math import ceil, floor, inf, log10
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm as _mm
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.pdfmetrics import registerFont, stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from vibesensor.report.car_diagram import DiagramBox, car_diagram_layout
from vibesensor.report.view_model import (
    CarDiagram,
    Fact,
    MechanicPage,
    OwnerPage,
    OwnerTone,
    QualitySection,
    ReportView,
    SpectrumChart,
    SpeedChart,
)

__all__ = ["render_report_pdf"]

MM: float = float(_mm)
PAGE_W, PAGE_H = float(A4[0]), float(A4[1])
MARGIN = 14 * MM
CONTENT_W = PAGE_W - 2 * MARGIN
# Names and labels the owner typed can be in any script; the PDF base fonts
# only cover Latin-1, so other letters drew as boxes. DejaVu Sans covers Latin,
# Greek and Cyrillic, and only the glyphs a report uses are embedded. Chinese,
# Japanese and Korean text is drawn in the standard Adobe CJK fonts, which PDF
# viewers supply, so no font file is shipped for them.
_FONT_DIR = Path(__file__).resolve().parent.parent / "data" / "fonts"
FONT = "VibeSensorSans"
BOLD = "VibeSensorSans-Bold"
_FACES = {
    FONT: TTFont(FONT, str(_FONT_DIR / "DejaVuSans.ttf")),
    BOLD: TTFont(BOLD, str(_FONT_DIR / "DejaVuSans-Bold.ttf")),
}
_CJK_FONT = {"zh": "STSong-Light", "ja": "HeiseiKakuGo-W5", "ko": "HYGothic-Medium"}
for _face in _FACES.values():
    registerFont(_face)
for _cid_font in _CJK_FONT.values():
    registerFont(UnicodeCIDFont(_cid_font))
_COVERED = {name: frozenset(face.face.charToGlyph) for name, face in _FACES.items()}
_HANGUL = ((0x1100, 0x11FF), (0x3130, 0x318F), (0xA960, 0xA97F), (0xAC00, 0xD7FF))
_KANA = ((0x3040, 0x30FF), (0x31F0, 0x31FF), (0xFF65, 0xFF9F))
_CJK = (
    (0x2E80, 0x2FDF),
    (0x3000, 0x303F),
    (0x3100, 0x312F),
    (0x31A0, 0x31BF),
    (0x3200, 0x9FFF),
    (0xF900, 0xFAFF),
    (0xFE30, 0xFE4F),
    (0xFF00, 0xFFEF),
    (0x20000, 0x2FA1F),
)


def _in(char: str, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(low <= ord(char) <= high for low, high in ranges)


def _font_runs(text: str, font: str) -> list[tuple[str, str]]:
    """*text* split into runs, each with a font that has its characters.

    A character the text font lacks is drawn in the CJK font of its script; a
    Han character is Japanese in a text with kana, else Chinese.
    """
    covered = _COVERED.get(font)
    if covered is None or all(ord(char) in covered for char in text):
        return [(text, font)]
    han = _CJK_FONT["ja"] if any(_in(char, _KANA) for char in text) else _CJK_FONT["zh"]
    runs: list[tuple[str, str]] = []
    for char in text:
        run_font = font
        if ord(char) not in covered:
            if _in(char, _HANGUL):
                run_font = _CJK_FONT["ko"]
            elif _in(char, _KANA):
                run_font = _CJK_FONT["ja"]
            elif _in(char, _CJK):
                run_font = han
        if runs and runs[-1][1] == run_font:
            runs[-1] = (runs[-1][0] + char, run_font)
        else:
            runs.append((char, run_font))
    return runs


def _text_width(text: str, font: str, size: float) -> float:
    return float(sum(stringWidth(run, run_font, size) for run, run_font in _font_runs(text, font)))


class _ReportCanvas(Canvas):  # type: ignore[misc]  # ReportLab ships no type hints
    """A canvas that draws each character in a font that has it."""

    def stringWidth(
        self,
        text: str,
        fontName: str | None = None,
        fontSize: float | None = None,
    ) -> float:
        return _text_width(text, fontName or self._fontname, fontSize or self._fontsize)

    def drawString(self, x: float, y: float, text: str, *args: Any, **kwargs: Any) -> None:
        font, size, leading = self._fontname, self._fontsize, self._leading
        runs = _font_runs(text, font)
        if runs == [(text, font)]:
            super().drawString(x, y, text, *args, **kwargs)
            return
        for run, run_font in runs:
            self.setFont(run_font, size, leading)
            super().drawString(x, y, run)
            x += stringWidth(run, run_font, size)
        self.setFont(font, size, leading)

    def drawRightString(self, x: float, y: float, text: str, *_args: Any, **_kwargs: Any) -> None:
        self.drawString(x - self.stringWidth(text), y, text)

    def drawCentredString(self, x: float, y: float, text: str, *_args: Any, **_kwargs: Any) -> None:
        self.drawString(x - self.stringWidth(text) / 2, y, text)


GAP = 4 * MM
_CONTENT_BOTTOM = MARGIN + 4 * MM  # keeps clear of the footer line
_CHART_H = 52 * MM
_CHART_MIN_H = 34 * MM

INK = colors.HexColor("#1a1c24")
MUTED = colors.HexColor("#5b5e68")
LINE = colors.HexColor("#c9ccd4")
SURFACE = colors.HexColor("#f4f5f8")
BRAND = colors.HexColor("#6d28d9")
BRAND_SOFT = colors.HexColor("#ede9fe")
GOOD = colors.HexColor("#0f7b45")
GOOD_SOFT = colors.HexColor("#e5f4ec")
WARN = colors.HexColor("#a15c07")
WARN_SOFT = colors.HexColor("#fdf1dc")
BAD = colors.HexColor("#b42318")
BAD_SOFT = colors.HexColor("#fde8e6")
GREY_SOFT = colors.HexColor("#eceef2")
SERIES = (BRAND, colors.HexColor("#8a8f9c"), colors.HexColor("#b4b8c2"), colors.HexColor("#d4d7de"))

_HEADER_COLUMNS = 3


def render_report_pdf(view: ReportView) -> bytes:
    """Render the owner page, the workshop page, and a third page only when needed.

    The third page carries the workshop charts when they do not fit on page 2,
    and the data-quality section when any check warns. When every check passes,
    data quality is one footer line on the last page.
    """
    charts_on_page2 = _charts_fit_on_workshop_page(view.mechanic)
    third_page = not charts_on_page2 or not view.quality.all_passed
    total = 3 if third_page else 2
    footer_line = view.quality.footer_line if view.quality.all_passed else None

    buffer = BytesIO()
    canvas = _ReportCanvas(buffer, pagesize=A4, pageCompression=1)
    canvas.setTitle(view.title)
    canvas.setAuthor("VibeSensor")
    canvas.setCreator("VibeSensor")
    _owner_page(canvas, view.owner, _header_band(canvas, view))
    _footer(canvas, view, 1, total, None)
    canvas.showPage()
    _mechanic_page(canvas, view.mechanic, with_charts=charts_on_page2)
    _footer(canvas, view, 2, total, None if third_page else footer_line)
    if third_page:
        canvas.showPage()
        y = PAGE_H - MARGIN
        if not charts_on_page2:
            y = _charts(canvas, view.mechanic, y, _CHART_H)
        if not view.quality.all_passed:
            _quality_section(canvas, view.quality, y)
        _footer(canvas, view, 3, total, footer_line)
    canvas.save()
    return buffer.getvalue()


# -- text primitives ---------------------------------------------------------------


def _lines(text: str, font: str, size: float, width: float) -> list[str]:
    """*text* wrapped at spaces to *width*; a word wider than that is broken."""
    lines: list[str] = []

    def finish(line: str) -> None:
        while len(line) > 1 and _text_width(line, font, size) > width:
            cut = len(line) - 1
            while cut > 1 and _text_width(line[:cut], font, size) > width:
                cut -= 1
            lines.append(line[:cut])
            line = line[cut:]
        lines.append(line)

    for paragraph in text.split("\n"):
        line = ""
        # Only plain spaces break: a non-breaking space keeps a unit with its number.
        for word in filter(None, paragraph.split(" ")):
            candidate = f"{line} {word}" if line else word
            if line and _text_width(candidate, font, size) > width:
                finish(line)
                line = word
            else:
                line = candidate
        if line:
            finish(line)
    return lines or [""]


def _paragraph(
    canvas: Canvas,
    text: str,
    x: float,
    y: float,
    width: float,
    *,
    font: str = FONT,
    size: float = 9,
    color: colors.Color = INK,
    leading: float | None = None,
) -> float:
    """Draw wrapped text with its first baseline at ``y``; return the y below it."""
    leading = leading or size * 1.32
    canvas.setFont(font, size)
    canvas.setFillColor(color)
    for line in _lines(text, font, size, width):
        canvas.drawString(x, y, line)
        y -= leading
    return y


def _paragraph_height(text: str, width: float, *, font: str = FONT, size: float = 9) -> float:
    return len(_lines(text, font, size, width)) * size * 1.32


def _section_title(canvas: Canvas, text: str, x: float, y: float) -> float:
    canvas.setFont(BOLD, 10.5)
    canvas.setFillColor(INK)
    canvas.drawString(x, y, text)
    return y - 5.5 * MM


def _box(
    canvas: Canvas,
    x: float,
    y_top: float,
    width: float,
    height: float,
    *,
    fill: colors.Color = SURFACE,
    stroke: colors.Color | None = None,
) -> None:
    canvas.setFillColor(fill)
    canvas.setStrokeColor(stroke or fill)
    canvas.roundRect(x, y_top - height, width, height, 2.5 * MM, stroke=1, fill=1)


def _bullets(
    canvas: Canvas,
    items: Sequence[str],
    x: float,
    y: float,
    width: float,
    *,
    size: float = 9,
    numbered: bool = True,
) -> float:
    for index, item in enumerate(items, start=1):
        canvas.setFont(BOLD, size)
        canvas.setFillColor(INK)
        canvas.drawString(x, y, f"{index}." if numbered else "\u2022")
        y = _paragraph(canvas, item, x + 4.5 * MM, y, width - 4.5 * MM, size=size) - 0.8 * MM
    return y


def _facts_grid(
    canvas: Canvas,
    facts: Sequence[Fact],
    x: float,
    y: float,
    width: float,
    *,
    columns: int,
    label_size: float = 7,
    value_size: float = 9,
) -> float:
    """Label-over-value cells, ``columns`` per row; return the y below the grid."""
    cell_w = width / columns
    for row_start in range(0, len(facts), columns):
        row = facts[row_start : row_start + columns]
        heights = []
        for index, fact in enumerate(row):
            cx = x + index * cell_w
            canvas.setFont(FONT, label_size)
            canvas.setFillColor(MUTED)
            canvas.drawString(cx, y, fact.label)
            end = _paragraph(
                canvas,
                fact.value,
                cx,
                y - value_size * 1.25,
                cell_w - 3 * MM,
                font=BOLD,
                size=value_size,
            )
            heights.append(y - end)
        y -= max(heights) + 1.5 * MM
    return y


@dataclass(frozen=True, slots=True)
class _Column:
    width: float
    bold: bool = False


def _table(
    canvas: Canvas,
    header: Sequence[str],
    rows: Sequence[Sequence[str]],
    x: float,
    y: float,
    columns: Sequence[_Column],
    *,
    size: float = 8,
    highlight: Sequence[bool] = (),
) -> float:
    """Simple ruled table with wrapping cells; return the y below it."""
    total_w = sum(column.width for column in columns)
    pad = 1.6 * MM
    leading = size * 1.25

    def draw_row(cells: Sequence[str], top: float, *, header_row: bool, shade: bool) -> float:
        wrapped = [
            _lines(cell, BOLD if header_row or column.bold else FONT, size, column.width - 2 * pad)
            for cell, column in zip(cells, columns, strict=True)
        ]
        height = max(len(lines) for lines in wrapped) * leading + 2 * pad - (leading - size)
        if header_row or shade:
            canvas.setFillColor(GREY_SOFT if header_row else BRAND_SOFT)
            canvas.rect(x, top - height, total_w, height, stroke=0, fill=1)
        cx = x
        for lines, column in zip(wrapped, columns, strict=True):
            canvas.setFont(BOLD if header_row or column.bold else FONT, size)
            canvas.setFillColor(MUTED if header_row else INK)
            ly = top - pad - size
            for line in lines:
                canvas.drawString(cx + pad, ly, line)
                ly -= leading
            cx += column.width
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.5)
        canvas.line(x, top - height, x + total_w, top - height)
        return top - height

    y = draw_row(header, y, header_row=True, shade=False)
    for index, row in enumerate(rows):
        y = draw_row(row, y, header_row=False, shade=index < len(highlight) and highlight[index])
    return y


def _footer(canvas: Canvas, view: ReportView, page: int, total: int, line: str | None) -> None:
    canvas.setFont(FONT, 7)
    canvas.setFillColor(MUTED)
    y = MARGIN - 6 * MM
    if line:
        lines = _lines(line, FONT, 7, CONTENT_W - 30 * MM)
        canvas.drawString(MARGIN, y + 3.2 * MM if len(lines) > 1 else y, lines[0])
        if len(lines) > 1:
            canvas.drawString(MARGIN, y, lines[1])
    else:
        canvas.drawString(MARGIN, y, view.title)
    canvas.drawRightString(PAGE_W - MARGIN, y, view.page_label(page, total))


# -- page 1 --------------------------------------------------------------------------


def _facts_grid_height(
    facts: Sequence[Fact],
    width: float,
    *,
    columns: int,
    value_size: float = 9,
) -> float:
    """Height ``_facts_grid`` will use for *facts*."""
    cell_w = width / columns
    total = 0.0
    for row_start in range(0, len(facts), columns):
        row = facts[row_start : row_start + columns]
        total += (
            max(
                value_size * 1.25
                + _paragraph_height(fact.value, cell_w - 3 * MM, font=BOLD, size=value_size)
                for fact in row
            )
            + 1.5 * MM
        )
    return total


def _header_band(canvas: Canvas, view: ReportView) -> float:
    top = PAGE_H - MARGIN
    inner_w = CONTENT_W - 8 * MM
    height = 14 * MM + _facts_grid_height(view.header, inner_w, columns=_HEADER_COLUMNS)
    _box(canvas, MARGIN, top, CONTENT_W, height, fill=BRAND_SOFT)
    canvas.setFont(BOLD, 13)
    canvas.setFillColor(BRAND)
    canvas.drawString(MARGIN + 4 * MM, top - 7 * MM, view.title)
    _facts_grid(
        canvas, view.header, MARGIN + 4 * MM, top - 12.5 * MM, inner_w, columns=_HEADER_COLUMNS
    )
    return top - height - GAP


_TONE_COLORS: dict[OwnerTone, tuple[colors.Color, colors.Color]] = {
    "good": (GOOD, GOOD_SOFT),
    "caution": (WARN, WARN_SOFT),
    "strong": (BAD, BAD_SOFT),
    "moderate": (WARN, WARN_SOFT),
    "muted": (MUTED, GREY_SOFT),
}


def _verdict_box(canvas: Canvas, owner: OwnerPage, y: float) -> float:
    accent, soft = _TONE_COLORS[owner.tone]
    inner_w = CONTENT_W - 10 * MM
    texts = [(owner.headline, BOLD, 15), (owner.description, FONT, 10.5)]
    if owner.candidate:
        texts.append((owner.candidate, BOLD, 10.5))
    has_level = bool(owner.level_word and owner.level_meaning)
    height = 8 * MM + sum(
        _paragraph_height(text, inner_w, font=font, size=size) for text, font, size in texts
    )
    if has_level:
        height += 7 * MM
    _box(canvas, MARGIN, y, CONTENT_W, height, fill=soft)
    canvas.setFillColor(accent)
    canvas.rect(MARGIN, y - height, 1.6 * MM, height, stroke=0, fill=1)
    ty = y - 8 * MM
    ty = _paragraph(
        canvas, owner.headline, MARGIN + 6 * MM, ty, inner_w, font=BOLD, size=15, color=accent
    )
    if has_level:
        _confidence_chip(canvas, owner, MARGIN + 6 * MM, ty - 1 * MM, accent)
        ty -= 7 * MM
    ty = _paragraph(canvas, owner.description, MARGIN + 6 * MM, ty - 0.5 * MM, inner_w, size=10.5)
    if owner.candidate:
        _paragraph(canvas, owner.candidate, MARGIN + 6 * MM, ty, inner_w, font=BOLD, size=10.5)
    return y - height - GAP


def _confidence_chip(
    canvas: Canvas, owner: OwnerPage, x: float, y: float, accent: colors.Color
) -> None:
    label = f"{owner.level_word}"
    meaning = f"{owner.level_meaning}"
    canvas.setFont(FONT, 9)
    canvas.setFillColor(MUTED)
    canvas.drawString(x, y, owner.confidence_label)
    x += canvas.stringWidth(owner.confidence_label, FONT, 9) + 2 * MM
    canvas.setFont(BOLD, 9)
    label_w = canvas.stringWidth(label, BOLD, 9) + 5 * MM
    canvas.setFillColor(accent)
    canvas.roundRect(x, y - 1.6 * MM, label_w, 5.2 * MM, 1.5 * MM, stroke=0, fill=1)
    canvas.setFillColor(colors.white)
    canvas.drawString(x + 2.5 * MM, y, label)
    canvas.setFillColor(INK)
    canvas.setFont(FONT, 9)
    canvas.drawString(x + label_w + 2 * MM, y, meaning)


def _owner_page(canvas: Canvas, owner: OwnerPage, y: float) -> None:
    y = _verdict_box(canvas, owner, y)
    diagram_w = 62 * MM
    text_w = CONTENT_W - diagram_w - GAP
    _car_diagram(canvas, owner.diagram, MARGIN + text_w + GAP, y)
    x = MARGIN
    if owner.reasons_title and owner.reasons:
        y = _section_title(canvas, owner.reasons_title, x, y - 2 * MM)
        y = _bullets(canvas, owner.reasons, x, y, text_w) - 2 * MM
    if owner.covered_title and owner.covered:
        y = _section_title(canvas, owner.covered_title, x, y - 2 * MM)
        y = _paragraph(canvas, owner.covered, x, y, text_w) - 1 * MM
    if owner.not_covered_title and owner.not_covered:
        y = _section_title(canvas, owner.not_covered_title, x, y - 2 * MM)
        y = _bullets(canvas, owner.not_covered, x, y, text_w, numbered=False) - 1 * MM
    if owner.felt_title and owner.felt:
        y = _section_title(canvas, owner.felt_title, x, y - 2 * MM)
        y = _paragraph(canvas, owner.felt, x, y, text_w) - 1 * MM
    if owner.confirm_title and owner.confirm:
        y = _step_box(
            canvas, owner.confirm_title, owner.confirm, None, x, y - 2 * MM, text_w, WARN_SOFT
        )
    if owner.recapture_title and owner.recapture:
        y = _section_title(canvas, owner.recapture_title, x, y - 2 * MM)
        y = _bullets(canvas, owner.recapture, x, y, text_w) - 2 * MM
    else:
        y = _step_box(
            canvas,
            owner.next_step_title,
            owner.next_step,
            owner.fallback_step,
            x,
            y - 2 * MM,
            text_w,
            SURFACE,
        )
    if owner.verify_title and owner.verify:
        y = _section_title(canvas, owner.verify_title, x, y - 2 * MM)
        _paragraph(canvas, owner.verify, x, y, text_w)


def _step_box(
    canvas: Canvas,
    title: str,
    body: str,
    fallback: str | None,
    x: float,
    y: float,
    width: float,
    fill: colors.Color,
) -> float:
    inner = width - 8 * MM
    height = 11 * MM + _paragraph_height(body, inner, font=BOLD, size=11)
    if fallback:
        height += _paragraph_height(fallback, inner, size=10) + 1.5 * MM
    _box(canvas, x, y, width, height, fill=fill)
    canvas.setFont(FONT, 7.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(x + 4 * MM, y - 5 * MM, title.upper())
    ty = _paragraph(canvas, body, x + 4 * MM, y - 10 * MM, inner, font=BOLD, size=11)
    if fallback:
        _paragraph(canvas, fallback, x + 4 * MM, ty - 1.5 * MM, inner, size=10, color=MUTED)
    return y - height - GAP


# -- car diagram -----------------------------------------------------------------------

# The PDF draws the diagram's levels at 7 pt.
_DIAGRAM_FONT_SIZE = 7


def _car_diagram(canvas: Canvas, diagram: CarDiagram, x: float, y_top: float) -> None:
    """Draw *diagram* in its 62 x 112 mm box with its top-left corner at (*x*, *y_top*)."""
    layout = car_diagram_layout(diagram, label_font_mm=_DIAGRAM_FONT_SIZE / MM)

    def at(mx: float, my: float) -> tuple[float, float]:
        # The layout is in millimetres from the box's top-left corner, y down.
        return x + mx * MM, y_top - my * MM

    def round_rect(box: DiagramBox, radius_mm: float, *, stroke: int) -> None:
        left, bottom = at(box.x, box.y + box.height)
        canvas.roundRect(
            left, bottom, box.width * MM, box.height * MM, radius_mm * MM, stroke=stroke, fill=1
        )

    _box(canvas, x, y_top, layout.width * MM, layout.height * MM, fill=SURFACE)
    canvas.setFont(BOLD, 7)
    canvas.setFillColor(MUTED)
    canvas.drawCentredString(*at(layout.width / 2, 5.5), layout.front_label)
    canvas.setStrokeColor(MUTED)
    canvas.setLineWidth(1)
    canvas.setFillColor(colors.white)
    round_rect(layout.body, layout.body_radius, stroke=1)
    canvas.setFillColor(GREY_SOFT)
    for window in layout.windows:
        round_rect(window, 1.5, stroke=0)
    if layout.zone is not None:
        canvas.setFillColor(BRAND_SOFT)
        canvas.setStrokeColor(BRAND)
        canvas.setLineWidth(1)
        round_rect(layout.zone, 2, stroke=1)
    for wheel in layout.wheels:
        canvas.setFillColor(BRAND if wheel.highlighted else colors.HexColor("#3a3d46"))
        round_rect(DiagramBox(wheel.x, wheel.y, wheel.width, wheel.height), 1.2, stroke=0)
    canvas.setStrokeColor(MUTED)
    canvas.setLineWidth(0.4)
    for marker in layout.markers:
        if (leader := marker.leader) is not None:
            canvas.line(*at(leader.x1, leader.y1), *at(leader.x2, leader.y2))
    for marker in layout.markers:
        canvas.setStrokeColor(colors.white)
        canvas.setLineWidth(1)
        canvas.setFillColor(BRAND if marker.strongest else colors.HexColor("#9aa0ad"))
        canvas.circle(*at(marker.cx, marker.cy), marker.r * MM, stroke=1, fill=1)
    canvas.setFillColor(INK)
    for marker in layout.markers:
        if (text := marker.text) is None:
            continue
        canvas.setFont(BOLD if marker.strongest else FONT, _DIAGRAM_FONT_SIZE)
        draw = canvas.drawRightString if text.anchor == "end" else canvas.drawString
        draw(*at(text.x, text.y), marker.value)


# -- page 2 --------------------------------------------------------------------------


def _mechanic_tables(canvas: Canvas, page: MechanicPage) -> float:
    """Title, conditions, worksheet, amplitudes, and ruled-out list; return the y below."""
    y = PAGE_H - MARGIN
    canvas.setFont(BOLD, 13)
    canvas.setFillColor(BRAND)
    canvas.drawString(MARGIN, y - 5 * MM, page.title)
    y -= 11 * MM
    y = _section_title(canvas, page.conditions_title, MARGIN, y)
    y = _facts_grid(canvas, page.conditions, MARGIN, y, CONTENT_W, columns=4, value_size=8) - 1 * MM

    y = _section_title(canvas, page.worksheet_title, MARGIN, y - 1 * MM)
    if page.worksheet:
        widths = (0.23, 0.15, 0.13, 0.15, 0.10, 0.13, 0.11)
        y = _table(
            canvas,
            page.worksheet_header,
            [
                (
                    row.order,
                    row.frequency,
                    row.speeds,
                    row.phases,
                    row.present,
                    row.location,
                    row.level,
                )
                for row in page.worksheet
            ],
            MARGIN,
            y,
            [_Column(CONTENT_W * w, bold=i == 0) for i, w in enumerate(widths)],
            size=7.5,
            highlight=[row.diagnosed for row in page.worksheet],
        )
    if page.worksheet_empty:
        y = _paragraph(canvas, page.worksheet_empty, MARGIN, y - 1 * MM, CONTENT_W, size=8.5)
    if page.felt_title:
        # The felt note ends a line lower than a table's rule, so less space follows it.
        y = _felt_table(canvas, page, y - GAP - 2 * MM) - GAP - 1 * MM
    else:
        y -= GAP + 5 * MM

    half = (CONTENT_W - GAP) / 2
    top = y
    left_y = _section_title(canvas, page.amplitude_title, MARGIN, top)
    left_y = _table(
        canvas,
        page.amplitude_header,
        [(row.location, row.amplitude, row.ratio) for row in page.amplitudes],
        MARGIN,
        left_y,
        [_Column(half * 0.40), _Column(half * 0.38), _Column(half * 0.22)],
        size=7.5,
        highlight=[row.strongest for row in page.amplitudes],
    )
    if page.amplitude_note:
        # Below the table's bottom rule, as the felt note.
        left_y = _paragraph(canvas, page.amplitude_note, MARGIN, left_y - 3.5 * MM, half, size=7.5)
    right_x = MARGIN + half + GAP
    right_y = _section_title(canvas, page.ruled_out_title, right_x, top)
    for line in page.ruled_out:
        right_y = _paragraph(canvas, line, right_x, right_y, half, size=8) - 1 * MM
    y = min(left_y, right_y) - GAP
    return y


def _felt_table(canvas: Canvas, page: MechanicPage, y: float) -> float:
    """The causes by their level where the occupants sit; return the y below."""
    y = _section_title(canvas, page.felt_title or "", MARGIN, y)
    if page.felt:
        widths = (0.28, 0.18, 0.10, 0.20, 0.24)
        y = _table(
            canvas,
            page.felt_header,
            [(row.cause, row.level, row.share, row.judged, row.workshop) for row in page.felt],
            MARGIN,
            y,
            [_Column(CONTENT_W * w, bold=i == 0) for i, w in enumerate(widths)],
            size=7.5,
            highlight=[row.first for row in page.felt],
        )
        # Room for the note's first line below the table's bottom rule.
        y -= 2.5 * MM
    if page.felt_note:
        y = _paragraph(canvas, page.felt_note, MARGIN, y - 1 * MM, CONTENT_W, size=7.5)
    return y


def _shop_height(page: MechanicPage) -> float:
    inner = CONTENT_W - 8 * MM
    return 9 * MM + sum(
        _paragraph_height(line, inner - 4 * MM, size=8.5) + 1 * MM for line in page.shop
    )


def _chart_room(page: MechanicPage, y: float) -> float:
    return y - _shop_height(page) - 2 * GAP - _CONTENT_BOTTOM


def _charts_fit_on_workshop_page(page: MechanicPage) -> bool:
    """Lay the page-2 tables out on a scratch canvas to see whether the charts still fit."""
    if page.spectrum is None and page.speed_chart is None:
        return True
    y = _mechanic_tables(_ReportCanvas(BytesIO(), pagesize=A4), page)
    return _chart_room(page, y) >= _CHART_MIN_H


def _mechanic_page(canvas: Canvas, page: MechanicPage, *, with_charts: bool) -> None:
    y = _mechanic_tables(canvas, page)
    if with_charts:
        y = _charts(canvas, page, y, min(_CHART_H, _chart_room(page, y)))
    _shop_box(canvas, page, y)


def _charts(canvas: Canvas, page: MechanicPage, y: float, chart_h: float) -> float:
    """Spectrum and amplitude-vs-speed side by side (or one full width); return the y below."""
    half = (CONTENT_W - GAP) / 2
    if page.spectrum and page.speed_chart:
        _spectrum_chart(canvas, page.spectrum, MARGIN, y, half, chart_h)
        _speed_chart(canvas, page.speed_chart, MARGIN + half + GAP, y, half, chart_h)
    elif page.spectrum:
        _spectrum_chart(canvas, page.spectrum, MARGIN, y, CONTENT_W, chart_h)
    elif page.speed_chart:
        _speed_chart(canvas, page.speed_chart, MARGIN, y, CONTENT_W, chart_h)
    else:
        return y
    return y - chart_h - GAP


def _shop_box(canvas: Canvas, page: MechanicPage, y: float) -> None:
    inner = CONTENT_W - 8 * MM
    _box(canvas, MARGIN, y, CONTENT_W, _shop_height(page), fill=SURFACE, stroke=LINE)
    canvas.setFont(BOLD, 10)
    canvas.setFillColor(INK)
    canvas.drawString(MARGIN + 4 * MM, y - 6 * MM, page.shop_title)
    ty = y - 11 * MM
    for line in page.shop:
        canvas.setFillColor(BRAND)
        canvas.circle(MARGIN + 5 * MM, ty + 1.1 * MM, 0.7 * MM, stroke=0, fill=1)
        ty = _paragraph(canvas, line, MARGIN + 8 * MM, ty, inner - 4 * MM, size=8.5) - 1 * MM


# -- charts --------------------------------------------------------------------------


def _nice_step(span: float, target_ticks: int) -> float:
    raw = span / max(1, target_ticks)
    magnitude = 10 ** floor(log10(raw)) if raw > 0 else 1.0
    for factor in (1, 2, 2.5, 5, 10):
        if raw <= factor * magnitude:
            return factor * magnitude
    return 10 * magnitude


def _axes(
    canvas: Canvas,
    title: str,
    x: float,
    y_top: float,
    width: float,
    height: float,
    x_range: tuple[float, float],
    y_max: float,
    x_unit: str,
    y_unit: str,
    top_pad: float = 0.0,
) -> tuple[float, float, float, float]:
    """Draw title, frame, ticks; return the plot area (left, bottom, width, height)."""
    canvas.setFont(BOLD, 8.5)
    canvas.setFillColor(INK)
    canvas.drawString(x, y_top - 3 * MM, title)
    left, bottom = x + 11 * MM, y_top - height + 8 * MM
    plot_w, plot_h = width - 13 * MM, height - 15 * MM - top_pad
    canvas.setStrokeColor(LINE)
    canvas.setLineWidth(0.5)
    canvas.rect(left, bottom, plot_w, plot_h, stroke=1, fill=0)
    canvas.setFont(FONT, 6.5)
    canvas.setFillColor(MUTED)
    x0, x1 = x_range
    step = _nice_step(x1 - x0, 6)
    tick = ceil(x0 / step) * step
    while tick <= x1 + 1e-9:
        px = left + (tick - x0) / (x1 - x0) * plot_w
        canvas.line(px, bottom, px, bottom - 1 * MM)
        canvas.drawCentredString(px, bottom - 3.5 * MM, f"{tick:g}")
        tick += step
    canvas.drawRightString(left + plot_w, bottom - 6.5 * MM, x_unit)
    ystep = _nice_step(y_max, 4)
    tick = 0.0
    while tick <= y_max + 1e-9:
        py = bottom + tick / y_max * plot_h
        canvas.setStrokeColor(GREY_SOFT)
        canvas.line(left, py, left + plot_w, py)
        canvas.drawRightString(left - 1.2 * MM, py - 2, f"{tick:g}")
        tick += ystep
    canvas.saveState()
    canvas.translate(x + 2.5 * MM, bottom + plot_h / 2)
    canvas.rotate(90)
    canvas.drawCentredString(0, 0, y_unit)
    canvas.restoreState()
    return left, bottom, plot_w, plot_h


def _spectrum_chart(
    canvas: Canvas, chart: SpectrumChart, x: float, y_top: float, width: float, height: float
) -> None:
    peak_max = max(amplitude for _hz, amplitude in chart.peaks)
    y_max = max(peak_max, chart.floor_mg or 0.0) * 1.18
    ystep = _nice_step(y_max, 4)
    y_max = ceil(y_max / ystep) * ystep
    # Room above the plot for a second row of marker labels.
    left, bottom, plot_w, plot_h = _axes(
        canvas,
        chart.title,
        x,
        y_top,
        width,
        height,
        (0.0, chart.x_max_hz),
        y_max,
        "Hz",
        "mg",
        top_pad=2.4 * MM,
    )

    def px(hz: float) -> float:
        return left + hz / chart.x_max_hz * plot_w

    def py(amplitude: float) -> float:
        return bottom + min(amplitude, y_max) / y_max * plot_h

    # Orders a few hertz apart (a six's E3 next to P2) would print their labels
    # over each other: a label that would touch the one before goes a line up.
    row_ends = [-inf, -inf]
    for marker in chart.markers:
        if marker.hz > chart.x_max_hz:
            continue
        diagnosed = marker.code == chart.highlight
        canvas.setStrokeColor(BRAND if diagnosed else MUTED)
        canvas.setLineWidth(0.8 if diagnosed else 0.4)
        canvas.setDash(2, 2)
        canvas.line(px(marker.hz), bottom, px(marker.hz), bottom + plot_h)
        canvas.setDash()
        font = BOLD if diagnosed else FONT
        half = canvas.stringWidth(marker.label, font, 6.5) / 2
        row = next((row for row, end in enumerate(row_ends) if px(marker.hz) - half > end), 0)
        row_ends[row] = px(marker.hz) + half + 0.8 * MM
        canvas.setFont(font, 6.5)
        canvas.setFillColor(BRAND if diagnosed else MUTED)
        canvas.drawCentredString(
            px(marker.hz), bottom + plot_h + (1.2 + 2.4 * row) * MM, marker.label
        )
    if chart.floor_mg is not None:
        canvas.setStrokeColor(GOOD)
        canvas.setLineWidth(0.6)
        canvas.setDash(4, 2)
        canvas.line(left, py(chart.floor_mg), left + plot_w, py(chart.floor_mg))
        canvas.setDash()
        canvas.setFont(FONT, 6)
        canvas.setFillColor(GOOD)
        canvas.drawString(left + 1 * MM, py(chart.floor_mg) + 1 * MM, chart.floor_label)
    canvas.setStrokeColor(INK)
    canvas.setFillColor(INK)
    canvas.setLineWidth(1.1)
    for hz, amplitude in chart.peaks:
        if hz > chart.x_max_hz:
            continue
        canvas.line(px(hz), bottom, px(hz), py(amplitude))
        canvas.circle(px(hz), py(amplitude), 0.55 * MM, stroke=0, fill=1)


def _speed_chart(
    canvas: Canvas, chart: SpeedChart, x: float, y_top: float, width: float, height: float
) -> None:
    speeds = [speed for series in chart.series for speed, _amp in series.points]
    amplitudes = [amp for series in chart.series for _speed, amp in series.points]
    x0, x1 = floor(min(speeds) / 10) * 10, ceil(max(speeds) / 10) * 10
    y_max = max(amplitudes) * 1.18
    ystep = _nice_step(y_max, 4)
    y_max = ceil(y_max / ystep) * ystep
    legend_h = 7 * MM
    left, bottom, plot_w, plot_h = _axes(
        canvas,
        chart.title,
        x,
        y_top,
        width,
        height,
        (x0, x1),
        y_max,
        chart.speed_unit,
        "mg",
        top_pad=legend_h,
    )
    legend_x = left
    legend_y = y_top - 3 * MM - legend_h
    for index, series in reversed(list(enumerate(chart.series))):
        color = SERIES[min(index, len(SERIES) - 1)]
        canvas.setStrokeColor(color)
        canvas.setLineWidth(1.6 if series.strongest else 0.9)
        path = canvas.beginPath()
        for point_index, (speed, amplitude) in enumerate(series.points):
            pxv = left + (speed - x0) / (x1 - x0) * plot_w
            pyv = bottom + amplitude / y_max * plot_h
            if point_index == 0:
                path.moveTo(pxv, pyv)
            else:
                path.lineTo(pxv, pyv)
        canvas.drawPath(path, stroke=1, fill=0)
    canvas.setFont(FONT, 6.5)
    lx, ly = legend_x, legend_y
    for index, series in enumerate(chart.series):
        entry_w = 7 * MM + canvas.stringWidth(series.label, FONT, 6.5)
        if lx + entry_w > left + plot_w and lx > legend_x:
            lx, ly = legend_x, ly - 3 * MM
        color = SERIES[min(index, len(SERIES) - 1)]
        canvas.setStrokeColor(color)
        canvas.setLineWidth(1.6 if series.strongest else 0.9)
        canvas.line(lx, ly + 0.8 * MM, lx + 4 * MM, ly + 0.8 * MM)
        canvas.setFillColor(INK)
        canvas.drawString(lx + 5 * MM, ly, series.label)
        lx += entry_w


# -- page 3 --------------------------------------------------------------------------


def _quality_section(canvas: Canvas, quality: QualitySection, y: float) -> None:
    canvas.setFont(BOLD, 13)
    canvas.setFillColor(BRAND)
    canvas.drawString(MARGIN, y - 5 * MM, quality.title)
    y -= 12 * MM
    if quality.checks:
        y = (
            _table(
                canvas,
                quality.header,
                [(check.label, check.state, check.detail) for check in quality.checks],
                MARGIN,
                y,
                [
                    _Column(CONTENT_W * 0.28, bold=True),
                    _Column(CONTENT_W * 0.10),
                    _Column(CONTENT_W * 0.62),
                ],
                size=8,
                highlight=[not check.passed for check in quality.checks],
            )
            - GAP
            - 2 * MM
        )
    for warning in quality.warnings:
        canvas.setFillColor(WARN)
        canvas.circle(MARGIN + 1.2 * MM, y + 1.1 * MM, 0.8 * MM, stroke=0, fill=1)
        y = _paragraph(canvas, warning, MARGIN + 4 * MM, y, CONTENT_W - 4 * MM, size=9) - 1.5 * MM
    y -= GAP
    _facts_grid(canvas, quality.traceability, MARGIN, y, CONTENT_W, columns=2)
