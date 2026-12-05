"""The short speed/RPM history the sample builder aligns analysis windows against."""

from __future__ import annotations

import pytest

from vibesensor.speed.timed_observation import (
    TimedScalarObservation,
    append_timed_observation,
    resolve_timed_observation,
)


def _history(*points: tuple[float, float]) -> tuple[TimedScalarObservation, ...]:
    return tuple(TimedScalarObservation(value=v, monotonic_s=t) for v, t in points)


def test_observations_older_than_thirty_seconds_are_dropped_on_the_next_append() -> None:
    history = _history((10.0, 0.0), (20.0, 1.0), (30.0, 20.0))

    updated = append_timed_observation(history, value=40.0, monotonic_s=31.0, now_s=31.0)

    # 0.0 is 31 s old; 1.0 is exactly 30 s old and is kept.
    assert [obs.monotonic_s for obs in updated] == [1.0, 20.0, 31.0]


def test_a_missing_value_still_prunes_old_observations() -> None:
    history = _history((10.0, 0.0), (20.0, 25.0))

    updated = append_timed_observation(history, value=None, monotonic_s=40.0, now_s=40.0)

    assert updated == _history((20.0, 25.0))


def test_the_history_keeps_only_the_newest_128_observations() -> None:
    history: tuple[TimedScalarObservation, ...] = ()
    for step in range(200):
        t = step * 0.1
        history = append_timed_observation(history, value=float(step), monotonic_s=t, now_s=t)

    assert len(history) == 128
    assert history[0].value == 72.0
    assert history[-1].value == 199.0


@pytest.mark.parametrize(
    ("target_mono_s", "aligned"),
    [(11.0, True), (11.5, False), (9.0, True), (8.75, False)],
)
def test_one_observation_aligns_up_to_the_tolerance_and_not_beyond(
    target_mono_s: float, aligned: bool
) -> None:
    lookup = resolve_timed_observation(
        _history((50.0, 10.0)), target_mono_s=target_mono_s, tolerance_s=1.0
    )

    assert lookup.aligned is aligned
    assert lookup.value == (50.0 if aligned else None)
