"""Sensor/location helpers for diagnostics."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import numpy.typing as npt

from vibesensor.domain.locations import is_wheel_location, location_code_for_label
from vibesensor.domain.locations import label_for_code as _label_for_code
from vibesensor.recording.run_schema import RunMetadata, RunSensorMetadata
from vibesensor.recording.sample_columns import SampleColumns, coded, first_seen, rows_of_groups


def _sensor_snapshot_label(snapshot: RunSensorMetadata, *, lang: str = "en") -> str:
    del lang
    location_code = snapshot.location_code.strip()
    if location_code:
        translated = _label_for_code(location_code)
        return str(translated) if translated else location_code
    return _unplaced_sensor_label(snapshot.display_name, snapshot.sensor_id)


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
            _sensor_snapshot_label(snapshot)
            if snapshot is not None
            else _sample_location_label(location, sensor_name, sensor_id)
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
def _sample_location_label(location: str, sensor_name: str, sensor_id: str) -> str:
    """The label of a sample with location code *location* from sensor *sensor_name*."""
    location_code = location.strip()
    if location_code:
        translated = _label_for_code(location_code)
        return str(translated) if translated else location_code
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
    """Return locations that remain present across the full run span."""
    label_of, labels = location_labels(samples, metadata)
    usable = ~np.isnan(samples.vibration_strength_db) & ~np.isnan(samples.t_s)
    by_location_times: dict[str, set[float]] = {}
    all_times: list[float] = []
    for location, rows in zip(
        labels, rows_of_groups(np.where(usable, label_of, -1), len(labels)), strict=True
    ):
        if location and rows.size:
            times = samples.t_s[rows].tolist()
            by_location_times[location] = set(times)
            all_times.extend(times)

    if not by_location_times:
        return set()
    if not all_times:
        return set(by_location_times.keys())

    run_start = min(all_times)
    run_end = max(all_times)
    run_duration = max(0.0, run_end - run_start)
    edge_tolerance_s = max(0.75, min(3.0, run_duration * 0.08))

    max_count = max((len(times) for times in by_location_times.values()), default=0)
    min_required_count = int(max_count * 0.80) if max_count >= 5 else 1

    connected: set[str] = set()
    for location, times in by_location_times.items():
        if not times:
            continue
        if len(times) < min_required_count:
            continue
        sorted_times = sorted(times)
        loc_start = sorted_times[0]
        loc_end = sorted_times[-1]
        if loc_start <= (run_start + edge_tolerance_s) and loc_end >= (run_end - edge_tolerance_s):
            max_internal_gap = max(
                (curr - prev for prev, curr in zip(sorted_times, sorted_times[1:], strict=False)),
                default=0.0,
            )
            if max_internal_gap <= (edge_tolerance_s * 2.0):
                connected.add(location)

    return connected
