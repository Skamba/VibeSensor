"""Operator-facing failure messages are non-empty and bounded."""

from __future__ import annotations

import pytest

from vibesensor.common.failure_utils import bounded_failure_message


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        pytest.param(RuntimeError("  disk full  "), "disk full", id="stripped"),
        pytest.param(RuntimeError(""), "RuntimeError", id="empty-uses-class-name"),
        pytest.param(RuntimeError("x" * 240), "x" * 240, id="longest-kept-whole"),
        pytest.param(RuntimeError("x" * 241), "x" * 237 + "...", id="cut-off-with-ellipsis"),
    ],
)
def test_bounded_failure_message(exc: BaseException, expected: str) -> None:
    assert bounded_failure_message(exc) == expected
