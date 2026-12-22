"""The short speed/RPM history the sample builder aligns analysis windows against."""

from __future__ import annotations

import pytest

from vibesensor.speed.timed_observation import TimedValue, append_timed_value, value_at


def _history(*points: tuple[float, float]) -> tuple[TimedValue, ...]:
    return tuple(TimedValue(value=v, monotonic_s=t) for v, t in points)


def test_readings_older_than_thirty_seconds_are_dropped_on_the_next_append() -> None:
    history = _history((10.0, 0.0), (20.0, 1.0), (30.0, 20.0))

    updated = append_timed_value(history, TimedValue(40.0, 31.0))

    # 0.0 is 31 s old; 1.0 is exactly 30 s old and is kept.
    assert [reading.monotonic_s for reading in updated] == [1.0, 20.0, 31.0]


def test_the_history_keeps_only_the_newest_128_readings() -> None:
    history: tuple[TimedValue, ...] = ()
    for step in range(200):
        history = append_timed_value(history, TimedValue(float(step), step * 0.1))

    assert len(history) == 128
    assert history[0].value == 72.0
    assert history[-1].value == 199.0


@pytest.mark.parametrize(
    ("target_s", "expected"),
    [
        pytest.param(8.75, None, id="too-long-before-the-first"),
        pytest.param(9.0, 50.0, id="before-the-first"),
        pytest.param(10.0, 50.0, id="at-a-reading"),
        pytest.param(10.25, 55.0, id="between-two-readings"),
        pytest.param(12.0, 70.0, id="after-the-second"),
        pytest.param(12.5, None, id="in-a-long-gap"),
        pytest.param(13.5, 90.0, id="only-the-later-one-is-near"),
        pytest.param(None, None, id="unknown-time"),
    ],
)
def test_the_value_at_a_time(target_s: float | None, expected: float | None) -> None:
    history = _history((50.0, 10.0), (70.0, 11.0), (90.0, 14.0))

    assert value_at(history, target_s) == expected
