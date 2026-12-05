"""Only an assigned location code places a sensor; its name never does."""

from __future__ import annotations

from dataclasses import replace

from test_support.analysis import sample_columns_of, sensor_frames_from_mappings
from test_support.core import standard_metadata
from test_support.synthetic_samples import make_sample

from vibesensor.analysis._sensor_locations import location_labels
from vibesensor.domain.locations import is_wheel_location
from vibesensor.recording.run_metadata import run_metadata_from_mapping
from vibesensor.recording.run_schema import RunMetadata, RunSensorMetadata


def _labels(rows: list[dict], metadata: RunMetadata | None = None) -> list[str]:
    label_of, labels = location_labels(
        sample_columns_of(sensor_frames_from_mappings(rows)), metadata
    )
    return [labels[index] for index in label_of]


def _row(sensor_name: str, *, location: str) -> dict:
    row = make_sample(t_s=0.0, speed_kmh=80.0, sensor_name=sensor_name, sensor_id="02aabbcc0001")
    row["location"] = location
    return row


def test_an_unplaced_sensor_named_like_a_wheel_is_not_at_that_wheel() -> None:
    (label,) = _labels([_row("front-left", location="")])

    assert not is_wheel_location(label)
    assert label.endswith("0001")


def test_an_unplaced_sensor_keeps_a_name_that_is_no_location() -> None:
    assert _labels([_row("Bracket probe", location="")]) == ["Bracket probe"]


def test_a_placed_sensor_is_at_its_location_whatever_its_name() -> None:
    assert _labels([_row("front-left", location="rear_right_wheel")]) == ["Rear Right Wheel"]


def test_the_run_snapshot_places_a_sensor_only_by_its_location_code() -> None:
    rows = [_row("front-left", location="")]
    unplaced = RunSensorMetadata(sensor_id="02aabbcc0001", display_name="front-left")
    metadata = replace(
        run_metadata_from_mapping({"run_id": "run-1", **standard_metadata()}),
        sensor_snapshots=(unplaced,),
    )

    (label,) = _labels(rows, metadata)
    assert not is_wheel_location(label)

    placed = replace(unplaced, location_code="front_left_wheel")
    assert _labels(rows, replace(metadata, sensor_snapshots=(placed,))) == ["Front Left Wheel"]
