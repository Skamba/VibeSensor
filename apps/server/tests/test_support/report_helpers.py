"""Shared helpers for report test modules."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from test_support.findings import NO_FAULT_DIAGNOSIS


def suitability_by_key(summary: dict) -> dict[str, dict]:
    """Index run_suitability items by their check_key."""
    return {
        str(item.get("check_key")): item
        for item in summary["run_suitability"]
        if isinstance(item, dict)
    }


def minimal_summary(**overrides: Any) -> dict:
    """Return a bare-minimum analysis summary that the report view model accepts.

    Callers can override or extend any key via keyword arguments.
    """
    base: dict = {
        "run_id": "run-01",
        "lang": "en",
        "metadata": {},
        "report_date": "",
        "duration_s": 0.0,
        "raw_sample_rate_hz": None,
        "start_time_utc": "",
        "end_time_utc": "",
        "warnings": [],
        "sensor_locations": [],
        "sensor_intensity_by_location": [],
        "sensor_count_used": 0,
        "most_likely_origin": {},
        "diagnosis": deepcopy(NO_FAULT_DIAGNOSIS),
        "top_causes": [],
        "findings": [],
        "speed_stats": {"min_kmh": None, "max_kmh": None},
        "phase_info": {"phase_pcts": {}},
        "run_suitability": [],
    }
    base.update(overrides)
    raw_metadata = base.get("metadata")
    raw_run_id = str(base.get("run_id") or "").strip()
    if isinstance(raw_metadata, dict) and raw_metadata and raw_run_id:
        metadata = dict(raw_metadata)
        metadata.setdefault("run_id", raw_run_id)
        base["metadata"] = metadata
    return base
