"""Report text in drawing order: right-to-left runs, Arabic joining, wrapping."""

from __future__ import annotations

import pytest

from vibesensor.report.pdf_text import FONT, _drawn, text_lines, text_width


@pytest.mark.parametrize(
    ("text", "drawn"),
    [
        pytest.param("Front left", "Front left", id="left-to-right-unchanged"),
        pytest.param("Sensor חיישן 3", "Sensor ןשייח 3", id="hebrew-inside-latin"),
        pytest.param("חיישן 12 קדמי", "ימדק 12 ןשייח", id="number-inside-hebrew"),
        pytest.param("חיישן 1.5", "ןשייח 1.5", id="number-after-hebrew"),
        pytest.param("(חיישן)", "(ןשייח)", id="brackets-keep-their-look"),
        pytest.param("(מושב) נהג", "(בשומ) גהנ", id="brackets-opened-left-to-right"),
        pytest.param("חיישן (קדמי)", "(ימדק) ןשייח", id="brackets-opened-right-to-left"),
        pytest.param(
            "\u05e9\u05b8\u05c1\u05dc\u05d5\u05b9\u05dd",  # shin-qamats-dot, lamed, vav-holam, mem
            "\u05dd\u05d5\u05b9\u05dc\u05e9\u05b8\u05c1",
            id="points-stay-on-their-letter",
        ),
        pytest.param("ب", "ﺏ", id="arabic-letter-alone"),
        pytest.param("بب", "ﺐﺑ", id="arabic-pair-joined"),
        pytest.param("لا", "ﻻ", id="lam-alef-ligature"),
        pytest.param("دب", "ﺏﺩ", id="dal-never-joins-forward"),
    ],
)
def test_text_is_drawn_in_reading_order_with_joined_letters(text: str, drawn: str) -> None:
    assert _drawn(text) == drawn


def test_a_right_to_left_name_wraps_at_spaces_like_any_other() -> None:
    name = "חיישן קדמי שמאלי ליד הגלגל"
    width = text_width("חיישן קדמי", FONT, 9) + 1

    lines = text_lines(name, FONT, 9, width)

    assert lines == ["חיישן קדמי", "שמאלי ליד", "הגלגל"]
