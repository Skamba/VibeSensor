"""Only an assigned location code places a sensor; its name never does."""

from __future__ import annotations

from dataclasses import replace

from test_support.analysis import run_analysis, sample_columns_of, sensor_frames_from_mappings
from test_support.core import standard_metadata
from test_support.synthetic_samples import make_noise_samples, make_sample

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


def _unnamed_sensors_rows(**locations: str) -> list[dict]:
    """Ten samples each of sensors ``a`` and ``b``: both advertise the firmware's name.

    Sensor ``a`` dropped 100 frames before the run, neither drops one in it.
    """
    rows = make_noise_samples(sensors=["a", "b"], speed_kmh=60.0, n_samples=10)
    for row in rows:
        sensor = row["sensor_name"]
        row.update(
            sensor_id={"a": "aabbccdd0001", "b": "aabbccdd0002"}[sensor],
            sensor_name="vibe-node",
            location=locations.get(sensor, ""),
            frames_dropped_total=100 if sensor == "a" else 0,
        )
    return rows


def test_unplaced_sensors_that_share_a_name_stay_two_sensors() -> None:
    # Every ESP advertises "vibe-node" until it is named.
    summary = run_analysis(_unnamed_sensors_rows())

    intensity = {row["location"]: row for row in summary["sensor_intensity_by_location"]}
    assert set(intensity) == {"vibe-node …0001", "vibe-node …0002"}
    assert summary["sensor_count_used"] == 2
    assert [row["sample_count"] for row in intensity.values()] == [10, 10]
    assert [row["dropped_frames_delta"] for row in intensity.values()] == [0, 0]


def test_a_shared_name_is_told_apart_by_as_much_of_the_ids_as_it_takes() -> None:
    rows = [_row("vibe-node", location=""), _row("vibe-node", location="")]
    rows[1]["sensor_id"] = "02ffeecc0001"
    rows += [_row("front-left", location=""), _row("front-left", location="")]
    rows[2]["sensor_id"] = "02ddeecc0001"
    rows[3]["sensor_id"] = "02ccbbaa0001"

    assert _labels(rows) == [
        "vibe-node …bcc0001",
        "vibe-node …ecc0001",
        "Sensor …c0001",
        "Sensor …a0001",
    ]
    # A name one sensor has stays as it is.
    assert _labels(rows[:1]) == ["vibe-node"]


def test_two_sensors_at_one_location_count_only_their_own_dropped_frames() -> None:
    rows = _unnamed_sensors_rows(a="front_left_wheel", b="front_left_wheel")
    for row in rows:
        if row["sensor_id"].endswith("0002") and row["t_s"] >= 5.0:
            row["frames_dropped_total"] = 7  # 7 frames lost during the run

    (intensity,) = run_analysis(rows)["sensor_intensity_by_location"]

    assert intensity["location"] == "Front Left Wheel"
    assert intensity["sample_count"] == 20
    assert intensity["dropped_frames_delta"] == 7
