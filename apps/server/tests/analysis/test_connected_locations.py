"""Which sensor locations stayed connected throughout the run.

Order confidence, diffuse excitation and location scoring count only these, so
a sensor that missed a stretch of the drive must not count as one.
"""

from __future__ import annotations

from collections.abc import Iterable

from test_support.analysis import sample_columns_of, sensor_frames_from_mappings
from test_support.synthetic_samples import make_sample

from vibesensor.analysis._sensor_locations import locations_connected_throughout_run


def _connected(present: dict[str, Iterable[int]]) -> set[str]:
    """The connected locations of a 60 s drive whose sensors report at the given seconds."""
    seconds = {name: set(ticks) for name, ticks in present.items()}
    rows = [
        make_sample(
            t_s=float(second),
            speed_kmh=80.0,
            sensor_name=name,
            sensor_id=f"02aabbcc000{index}",
        )
        for second in range(60)
        for index, name in enumerate(seconds)
        if second in seconds[name]
    ]
    return locations_connected_throughout_run(sample_columns_of(sensor_frames_from_mappings(rows)))


def test_sensors_reporting_throughout_are_connected() -> None:
    assert _connected({"front-left": range(60), "rear-left": range(60)}) == {
        "Front Left Wheel",
        "Rear Left Wheel",
    }


def test_a_sensor_that_dropped_out_mid_run_is_not_connected_throughout() -> None:
    # 50 of the 60 s (over the 80 % count), but a 10 s dropout mid-run.
    present = {
        "front-left": range(60),
        "rear-left": range(60),
        "front-right": [*range(25), *range(35, 60)],
    }
    assert _connected(present) == {"Front Left Wheel", "Rear Left Wheel"}


def test_a_sensor_heard_at_too_few_moments_is_not_connected_throughout() -> None:
    # Every third second from start to end: no long gap, a third of the samples.
    present = {"front-left": range(60), "rear-left": range(60), "front-right": range(0, 60, 3)}
    assert _connected(present) == {"Front Left Wheel", "Rear Left Wheel"}


def test_a_sensor_that_joined_late_is_not_connected_throughout() -> None:
    present = {"front-left": range(60), "rear-left": range(60), "front-right": range(8, 60)}
    assert _connected(present) == {"Front Left Wheel", "Rear Left Wheel"}
