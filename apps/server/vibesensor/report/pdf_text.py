"""Text for the PDF report: fonts per character, Arabic joining, right-to-left order, wrapping.

Names the owner typed can be in any script, while the PDF base fonts only cover
Latin-1. The report embeds DejaVu Sans (Latin, Greek, Cyrillic, Hebrew, Arabic;
only the glyphs a report uses). Chinese, Japanese and Korean are drawn in the
standard Adobe CJK fonts, which PDF viewers supply. PDF draws glyphs left to
right as given, so Arabic letters get their joined forms here and Hebrew and
Arabic runs are put in reading order.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.pdfmetrics import registerFont, stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

__all__ = ["BOLD", "FONT", "ReportCanvas", "text_lines", "text_width"]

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
# A character the bold face lacks is drawn in the regular one.
_FALLBACK = {FONT: (FONT,), BOLD: (BOLD, FONT)}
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
    fonts = _FALLBACK.get(font)
    if fonts is None or all(ord(char) in _COVERED[font] for char in text):
        return [(text, font)]
    han = _CJK_FONT["ja"] if any(_in(char, _KANA) for char in text) else _CJK_FONT["zh"]
    runs: list[tuple[str, str]] = []
    for char in text:
        run_font = next((name for name in fonts if ord(char) in _COVERED[name]), font)
        if run_font == font and ord(char) not in _COVERED[font]:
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


# -- Arabic joining ----------------------------------------------------------------


@lru_cache(maxsize=1)
def _arabic_forms() -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """Each letter's positional forms, and each lam-alef ligature's, from Unicode.

    A presentation form decomposes to ``<initial> 0628``; a lam-alef ligature
    to ``<final> 0644 0622``.
    """
    letters: dict[str, dict[str, str]] = {}
    lam_alef: dict[str, dict[str, str]] = {}
    for code in (*range(0xFB50, 0xFE00), *range(0xFE70, 0xFF00)):
        form_char = chr(code)
        tag, *parts = unicodedata.decomposition(form_char).split() or ("",)
        form = tag.strip("<>")
        if form not in ("isolated", "initial", "medial", "final"):
            continue
        if code not in _COVERED[FONT] or code not in _COVERED[BOLD]:
            continue
        bases = [chr(int(part, 16)) for part in parts]
        if len(bases) == 1:
            letters.setdefault(bases[0], {})[form] = form_char
        elif len(bases) == 2 and bases[0] == "ل":
            lam_alef.setdefault(bases[1], {})[form] = form_char
    return letters, lam_alef


def _is_transparent(char: str) -> bool:
    return unicodedata.category(char) in ("Mn", "Me", "Cf")


def _shape_arabic(text: str) -> str:
    """*text* with each Arabic letter in the form its neighbours join it in."""
    if not any("؀" <= char <= "ۿ" for char in text):
        return text
    letters, lam_alef = _arabic_forms()

    def joins_next(char: str | None) -> bool:
        forms = letters.get(char or "")
        return char == "ـ" or (forms is not None and "medial" in forms)

    def joins_previous(char: str | None) -> bool:
        forms = letters.get(char or "")
        return char == "ـ" or (forms is not None and "final" in forms)

    def neighbour(index: int, step: int) -> str | None:
        index += step
        while 0 <= index < len(text) and _is_transparent(text[index]):
            index += step
        return text[index] if 0 <= index < len(text) else None

    shaped: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        previous, following = neighbour(index, -1), neighbour(index, 1)
        joined_before = joins_next(previous) and joins_previous(char)
        if char == "ل" and following in lam_alef and text[index + 1] == following:
            forms = lam_alef[following]
            shaped.append(forms.get("final" if joined_before else "isolated", char + following))
            index += 2
            continue
        joined_after = joins_next(char) and joins_previous(following)
        form = {
            (True, True): "medial",
            (True, False): "final",
            (False, True): "initial",
            (False, False): "isolated",
        }[(joined_before, joined_after)]
        shaped.append(letters.get(char, {}).get(form, char))
        index += 1
    return "".join(shaped)


# -- right-to-left order --------------------------------------------------------


_RTL = frozenset({"R", "AL"})
_NUMBER = frozenset({"EN", "AN"})
_NUMBER_JOINERS = frozenset({"CS", "ES", "ET"})
_MIRRORED = str.maketrans("()[]{}<>«»", ")(][}{><»«")


def _reversed_rtl_run(run: str) -> str:
    """A right-to-left *run* in drawing order; numbers keep reading left to right."""
    tokens: list[str] = []
    index = 0
    while index < len(run):
        end = index + 1
        if unicodedata.bidirectional(run[index]) in _NUMBER:
            while end < len(run) and (
                unicodedata.bidirectional(run[end]) in _NUMBER
                or (
                    unicodedata.bidirectional(run[end]) in _NUMBER_JOINERS
                    and end + 1 < len(run)
                    and unicodedata.bidirectional(run[end + 1]) in _NUMBER
                )
            ):
                end += 1
        # A combining mark stays after its base letter.
        while end < len(run) and _is_transparent(run[end]):
            end += 1
        tokens.append(run[index:end])
        index = end
    return "".join(
        token if unicodedata.bidirectional(token[0]) in _NUMBER else token.translate(_MIRRORED)
        for token in reversed(tokens)
    )


_PAIRS = {"(": ")", "[": "]", "{": "}", "<": ">", "«": "»"}


def _strong_directions(text: str) -> list[str]:
    """Each character's direction for ordering: ``"R"``, ``"L"`` or ``""`` (neutral).

    A bracket pair around right-to-left text takes the direction of the
    strong text before it, the report's left-to-right at the start (Unicode
    bidi rule N0), so it never splits from its partner.
    """
    directions = [
        "R" if kind in _RTL else "L" if kind == "L" else ""
        for kind in map(unicodedata.bidirectional, text)
    ]
    open_at: list[tuple[str, int]] = []
    for index, char in enumerate(text):
        if char in _PAIRS:
            open_at.append((_PAIRS[char], index))
        elif open_at and char == open_at[-1][0]:
            _, start = open_at.pop()
            inside = set(directions[start + 1 : index])
            if "L" in inside or "R" not in inside:
                direction = "L" if "L" in inside else ""
            else:
                before = next((d for d in reversed(directions[:start]) if d), "L")
                direction = "R" if before == "R" else "L"
            directions[start] = directions[index] = direction
    return directions


def _visual_order(text: str) -> str:
    """One line of *text* in drawing order, on the report's left-to-right base.

    Each stretch from a right-to-left letter to the last one before a
    left-to-right letter is reversed (a simplified Unicode bidi algorithm,
    enough for names and labels).
    """
    directions = _strong_directions(text)
    if "R" not in directions:
        return text
    ordered: list[str] = []
    index = 0
    while index < len(text):
        if directions[index] != "R":
            ordered.append(text[index])
            index += 1
            continue
        last_rtl = index
        scan = index
        while scan < len(text) and directions[scan] != "L":
            if directions[scan] == "R":
                last_rtl = scan
            scan += 1
        while last_rtl + 1 < len(text) and _is_transparent(text[last_rtl + 1]):
            last_rtl += 1
        ordered.append(_reversed_rtl_run(text[index : last_rtl + 1]))
        index = last_rtl + 1
    return "".join(ordered)


def _drawn(text: str) -> str:
    return _visual_order(_shape_arabic(text))


# -- measuring, wrapping, drawing -------------------------------------------------


def text_width(text: str, font: str, size: float) -> float:
    """The width *text* takes when drawn in *font* at *size*."""
    runs = _font_runs(_shape_arabic(text), font)
    return float(sum(stringWidth(run, run_font, size) for run, run_font in runs))


def text_lines(text: str, font: str, size: float, width: float) -> list[str]:
    """*text* wrapped at spaces to *width*; a word wider than that is broken."""
    lines: list[str] = []

    def finish(line: str) -> None:
        while len(line) > 1 and text_width(line, font, size) > width:
            cut = len(line) - 1
            while cut > 1 and text_width(line[:cut], font, size) > width:
                cut -= 1
            lines.append(line[:cut])
            line = line[cut:]
        lines.append(line)

    for paragraph in text.split("\n"):
        line = ""
        # Only plain spaces break: a non-breaking space keeps a unit with its number.
        for word in filter(None, paragraph.split(" ")):
            candidate = f"{line} {word}" if line else word
            if line and text_width(candidate, font, size) > width:
                finish(line)
                line = word
            else:
                line = candidate
        if line:
            finish(line)
    return lines or [""]


class ReportCanvas(Canvas):  # type: ignore[misc]  # ReportLab ships no type hints
    """A canvas that draws each character joined, in reading order, in a font that has it."""

    def stringWidth(
        self,
        text: str,
        fontName: str | None = None,
        fontSize: float | None = None,
    ) -> float:
        return text_width(text, fontName or self._fontname, fontSize or self._fontsize)

    def drawString(self, x: float, y: float, text: str, *args: Any, **kwargs: Any) -> None:
        font, size, leading = self._fontname, self._fontsize, self._leading
        drawn = _drawn(text)
        runs = _font_runs(drawn, font)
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
