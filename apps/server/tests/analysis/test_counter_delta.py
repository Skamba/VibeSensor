"""counter_delta: monotonic counter increase, ignoring resets."""

from __future__ import annotations

import pytest

from vibesensor.analysis._counters import counter_delta


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        pytest.param([], 0, id="empty"),
        pytest.param([5.0], 0, id="single-value"),
        pytest.param([0.0, 1.0, 3.0, 6.0], 6, id="monotonic-increase"),
        # A counter reset (a decrease) adds nothing: 5 + 0 + 5.
        pytest.param([0.0, 5.0, 2.0, 7.0], 10, id="reset-ignored"),
        pytest.param([3.0, 3.0, 3.0], 0, id="all-same-value"),
        pytest.param([-2.0, 0.0, 3.0], 5, id="negative-values"),
        # The total is truncated to whole counts: 0.3 is 0.
        pytest.param([0.0, 0.1, 0.3], 0, id="float-truncated"),
    ],
)
def test_counter_delta(values: list[float], expected: int) -> None:
    assert counter_delta(values) == expected
