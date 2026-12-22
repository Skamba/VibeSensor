"""Canonical exact vehicle-configuration loader.

Rows are schema-checked (pydantic) and provenance refs are resolved here. The
cross-field plausibility and source-evidence rules for the bundled data run in
the test suite (``tools/car_library/car_library_validation``), not at startup.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from vibesensor.common.data_files import resolve_static_data_file
from vibesensor.domain.vehicle_configuration import VehicleConfiguration
from vibesensor.settings._vehicle_configuration_rows import (
    validate_vehicle_configuration_rows,
    vehicle_configuration_from_row,
)
from vibesensor.settings._vehicle_configuration_shards import expand_shard_payload

LOGGER = logging.getLogger(__name__)

__all__ = ["load_vehicle_configurations"]

_VEHICLE_CONFIG_DATA_DIR = resolve_static_data_file("vehicle_configurations")


def load_vehicle_configurations(
    *, data_dir: Path = _VEHICLE_CONFIG_DATA_DIR
) -> list[VehicleConfiguration]:
    """Load every shard under *data_dir*; one bad shard makes the whole library empty."""

    if not data_dir.is_dir():
        LOGGER.warning("Could not load vehicle configurations: missing data dir %s", data_dir)
        return []
    configurations: list[VehicleConfiguration] = []
    shard_by_id: dict[str | None, Path] = {}
    for shard_path in sorted(data_dir.rglob("*.json")):
        try:
            rows = expand_shard_payload(json.loads(shard_path.read_text(encoding="utf-8")))
            shard = [
                vehicle_configuration_from_row(row)
                for row in validate_vehicle_configuration_rows(rows)
            ]
        except (OSError, ValueError) as exc:
            LOGGER.warning("Could not load vehicle configuration shard %s: %s", shard_path, exc)
            return []
        for configuration in shard:
            first_shard = shard_by_id.setdefault(configuration.id, shard_path)
            if first_shard != shard_path:
                LOGGER.warning(
                    "Vehicle configuration id %s appears in multiple shards: %s and %s",
                    configuration.id,
                    first_shard,
                    shard_path,
                )
                return []
        configurations.extend(shard)
    return configurations
