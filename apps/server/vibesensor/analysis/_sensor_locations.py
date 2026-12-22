"""Sensor/location helpers for diagnostics."""

from __future__ import annotations

from functools import lru_cache
from itertools import pairwise

import numpy as np
import numpy.typing as npt

from vibesensor.domain.locations import is_wheel_location, label_for_code, location_code_for_label
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sample_columns import SampleColumns, coded, first_seen, rows_of_groups


def location_labels(
    samples: SampleColumns,
    metadata: RunMetadata | None = None,
) -> tuple[npt.NDArray[np.intp], list[str]]:
    """Each sample's stable language-neutral location label, as an index into the labels.

    A sensor in *metadata*'s sensor snapshot has the label of its snapshot,
    another the label of its samples' own location code, name and sensor id.
    The labels come in the order a pass over the samples meets them in.
    """
    by_sensor: list[str] = []
    unplaced: list[bool] = []
    for location, sensor_name, sensor_id in samples.sensors:
        snapshot = metadata.sensor_snapshot_for(sensor_id) if metadata is not None else None
        by_sensor.append(
            _sensor_label(snapshot.location_code, snapshot.display_name, snapshot.sensor_id)
            if snapshot is not None
            else _sensor_label(location, sensor_name, sensor_id)
        )
        unplaced.append(not (snapshot.location_code if snapshot is not None else location).strip())
    sensor_ids = [sensor_id.strip() for _location, _name, sensor_id in samples.sensors]
    by_sensor = _unique_unplaced_labels(by_sensor, unplaced, sensor_ids)
    label_of_sensor, labels = coded(by_sensor)
    return first_seen(label_of_sensor[samples.sensor_of], labels)


def _unique_unplaced_labels(
    labels: list[str], unplaced: list[bool], sensor_ids: list[str]
) -> list[str]:
    """*labels*, each unplaced sensor's told apart from another sensor's of the same label.

    A placed sensor's label is its location, which sensors there share. An
    unplaced one is labelled by its name, and sensors that were never named
    advertise the same one (the firmware's ``vibe-node``): such a label is
    followed by the end of each sensor's id, as long as it takes to tell
    them apart. A label only one sensor has stays as it is.
    """
    ids_by_label: dict[str, set[str]] = {}
    for label, is_unplaced, sensor_id in zip(labels, unplaced, sensor_ids, strict=True):
        if is_unplaced:
            ids_by_label.setdefault(label, set()).add(sensor_id)
    shared = {label: ids for label, ids in ids_by_label.items() if len(ids) > 1}
    if not shared:
        return labels
    unique: list[str] = []
    for label, is_unplaced, sensor_id in zip(labels, unplaced, sensor_ids, strict=True):
        peers = shared.get(label) if is_unplaced else None
        if peers is None or not sensor_id:
            unique.append(label)
            continue
        digits = next(
            (
                count
                for count in range(4, max(map(len, peers)) + 1)
                if len({peer[-count:] for peer in peers}) == len(peers)
            ),
            len(sensor_id),
        )
        base = "Sensor" if label == fallback_location_label(sensor_id) else label
        unique.append(f"{base} …{sensor_id[-digits:]}")
    return unique


# A drive's samples come from a few sensors, and each step of the analysis asks
# for every sample's label.
@lru_cache(maxsize=256)
def _sensor_label(location: str, sensor_name: str, sensor_id: str) -> str:
    """The label of a sensor at location code *location*, else of its name or id."""
    location_code = location.strip()
    if location_code:
        return label_for_code(location_code) or location_code
    return _unplaced_sensor_label(sensor_name, sensor_id)


def _unplaced_sensor_label(sensor_name: str, sensor_id: str) -> str:
    """The label of a sensor with no location code.

    Only an assigned location places a sensor: a name that reads as a location
    ("front-left") would place it there, so such a sensor gets its id label.
    """
    name = sensor_name.strip()
    if name and location_code_for_label(name) is None and not is_wheel_location(name):
        return name
    sensor_id = sensor_id.strip()
    if sensor_id:
        return fallback_location_label(sensor_id)
    return "Unknown sensor"


def fallback_location_label(sensor_id: str) -> str:
    """Return a stable fallback label when no explicit location is available."""

    suffix = sensor_id[-4:] if len(sensor_id) >= 4 else sensor_id
    return f"Sensor …{suffix}" if suffix else "Unknown sensor"


def locations_connected_throughout_run(
    samples: SampleColumns,
    *,
    metadata: RunMetadata | None = None,
) -> set[str]:
    """The locations with samples from the run's start to its end, without a long gap."""
    label_of, labels = location_labels(samples, metadata)
    usable = ~np.isnan(samples.vibration_strength_db) & ~np.isnan(samples.t_s)
    times_at = {
        location: sorted(set(samples.t_s[rows].tolist()))
        for location, rows in zip(
            labels, rows_of_groups(np.where(usable, label_of, -1), len(labels)), strict=True
        )
        if location and rows.size
    }
    if not times_at:
        return set()
    run_start = min(times[0] for times in times_at.values())
    run_end = max(times[-1] for times in times_at.values())
    edge_tolerance_s = max(0.75, min(3.0, (run_end - run_start) * 0.08))
    max_count = max(map(len, times_at.values()))
    min_count = int(max_count * 0.80) if max_count >= 5 else 1
    return {
        location
        for location, times in times_at.items()
        if len(times) >= min_count
        and times[0] <= run_start + edge_tolerance_s
        and times[-1] >= run_end - edge_tolerance_s
        and all(after - before <= edge_tolerance_s * 2.0 for before, after in pairwise(times))
    }
